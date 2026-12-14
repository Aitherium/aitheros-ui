use std::any::Any;
use std::cell::RefCell;
use std::collections::{BTreeMap, HashMap};
use std::io::Read;
use std::rc::Rc;
use std::sync::{Arc, Mutex};
use std::task::{Context, Waker};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use blitz_control_protocol::ControlScriptBackend;
#[cfg(feature = "blitz-inspector")]
use blitz_control_protocol::{DebugError, DebugResponse};
use blitz_dom::{BaseDocument, DocGuard, DocGuardMut, Document, DocumentConfig, NodeId};
use blitz_script::native::{
    Guest, GuestHost, HostJob, NativeStorageBridge, Result as NativeResult, RuntimeBridge,
    Value as NativeValue,
};
use blitz_script::{BoundScriptDocument, FetchError, ScriptDocumentBackend, ScriptFetcher};
use blitz_traits::events::{BlitzPointerEvent, DomEvent, UiEvent};
use boa_engine::{Context as BoaContext, Source as BoaSource};
use serde_json::Value as JsonValue;
use url::Url;

use crate::commands::{ShellBackend, dispatch_json_command};

include!(concat!(env!("OUT_DIR"), "/blitz_embedded.rs"));

#[derive(Debug, Clone)]
enum PendingScrollOp {
    ScrollIntoView(String),
    SetScrollTop { selector: String, top: f64 },
}

pub struct EmbeddedBlitzScriptFetcher;

fn decompress_blitz_asset(
    compressed: &[u8],
    expected_len: usize,
    label: &str,
) -> Result<String, String> {
    let mut decoder = brotli::Decompressor::new(compressed, 4096);
    let mut decoded = String::with_capacity(expected_len);
    decoder
        .read_to_string(&mut decoded)
        .map_err(|error| format!("could not decompress embedded {label}: {error}"))?;
    Ok(decoded)
}

impl ScriptFetcher for EmbeddedBlitzScriptFetcher {
    fn fetch(&self, url: &Url) -> Result<String, FetchError> {
        if url.as_str() == BLITZ_JS_URL {
            decompress_blitz_asset(BLITZ_JS_BROTLI, BLITZ_JS_LEN, "JavaScript")
                .map_err(FetchError::InvalidData)
        } else {
            blitz_script::DefaultScriptFetcher.fetch(url)
        }
    }
}

/// Public `ps-boa-engine` (`boa_engine::Context`) bridge for ES2023+ evaluation.
pub struct BoaEngineBridge {
    context: RefCell<BoaContext>,
}

impl BoaEngineBridge {
    #[must_use]
    pub fn new() -> Self {
        Self {
            context: RefCell::new(BoaContext::default()),
        }
    }

    pub fn eval_json(&self, source: &str) -> Result<JsonValue, String> {
        let mut ctx = self.context.borrow_mut();
        let value = ctx
            .eval(BoaSource::from_bytes(source))
            .map_err(|err| format!("boa_engine eval error: {err}"))?;
        if value.is_undefined() {
            return Ok(JsonValue::Null);
        }
        value
            .to_json(&mut ctx)
            .map_err(|err| format!("boa_engine JSON conversion error: {err}"))
            .map(|opt| opt.unwrap_or(JsonValue::Null))
    }

    pub fn eval_text(&self, source: &str) -> Result<String, String> {
        let mut ctx = self.context.borrow_mut();
        let value = ctx
            .eval(BoaSource::from_bytes(source))
            .map_err(|err| format!("boa_engine eval error: {err}"))?;
        value
            .to_string(&mut ctx)
            .map(|s| s.to_std_string_escaped())
            .map_err(|err| format!("boa_engine toString error: {err}"))
    }
}

impl Default for BoaEngineBridge {
    fn default() -> Self {
        Self::new()
    }
}

fn json_to_native(value: &JsonValue) -> NativeValue {
    match value {
        JsonValue::Null => NativeValue::Null,
        JsonValue::Bool(b) => NativeValue::Bool(*b),
        JsonValue::Number(n) => NativeValue::Number(n.as_f64().unwrap_or(0.0)),
        JsonValue::String(s) => NativeValue::string(s),
        JsonValue::Array(items) => NativeValue::array(items.iter().map(json_to_native).collect()),
        JsonValue::Object(map) => {
            let obj = NativeValue::object("Object");
            for (k, v) in map {
                obj.put(k, json_to_native(v));
            }
            obj
        }
    }
}

struct TimerEntry {
    id: u64,
    deadline: Instant,
    callback: NativeValue,
    args: Vec<NativeValue>,
}

struct HookEvalCollector {
    doc: BaseDocument,
    evals: Vec<String>,
}

impl HookEvalCollector {
    fn new() -> Self {
        Self {
            doc: BaseDocument::new(DocumentConfig::default()),
            evals: Vec::new(),
        }
    }
}

impl Document for HookEvalCollector {
    fn inner(&self) -> DocGuard<'_> {
        DocGuard::Ref(&self.doc)
    }

    fn inner_mut(&mut self) -> DocGuardMut<'_> {
        DocGuardMut::Ref(&mut self.doc)
    }
}

fn parse_izumo_hook_call(script: &str) -> Option<(&'static str, Vec<JsonValue>)> {
    let trimmed = script.trim();
    if let Some(rest) = trimmed.strip_prefix("window.__IZUMO__._reply(") {
        let args_str = rest.strip_suffix(");").or_else(|| rest.strip_suffix(')'))?;
        let (id_str, after_id) = args_str.split_once(',')?;
        let (ok_str, payload_str) = after_id.split_once(',')?;
        let id: u64 = id_str.trim().parse().ok()?;
        let ok: bool = ok_str.trim().parse().ok()?;
        let payload: JsonValue = serde_json::from_str(payload_str.trim()).ok()?;
        return Some((
            "_reply",
            vec![
                JsonValue::from(id),
                JsonValue::Bool(ok),
                payload,
            ],
        ));
    }
    if let Some(rest) = trimmed.strip_prefix("window.__IZUMO__._emit(") {
        let args_str = rest.strip_suffix(");").or_else(|| rest.strip_suffix(')'))?;
        // Event name is serialized via serde_json::to_string(event), followed by ',' and JSON payload.
        let mut de = serde_json::Deserializer::from_str(args_str).into_iter::<JsonValue>();
        let event = de.next()?.ok()?;
        let rest_after_event = args_str[de.byte_offset()..].trim_start();
        let payload_str = rest_after_event.strip_prefix(',')?.trim();
        let payload: JsonValue = serde_json::from_str(payload_str).ok()?;
        return Some(("_emit", vec![event, payload]));
    }
    None
}

pub struct AitherBridge {
    global: Option<NativeValue>,
    storage: BTreeMap<String, NativeValue>,
    boa: Rc<BoaEngineBridge>,
    scroll_ops: Rc<RefCell<Vec<PendingScrollOp>>>,
    scroll_heights: Rc<RefCell<HashMap<String, f64>>>,
    timers: Vec<TimerEntry>,
    next_timer_id: u64,
    ipc_replies: Rc<RefCell<Vec<(u64, bool, JsonValue)>>>,
    reply_handler: Option<NativeValue>,
    queued_events: Arc<Mutex<Vec<(String, JsonValue)>>>,
    event_handler: Option<NativeValue>,
    poll_hooks: Rc<RefCell<Vec<izumo::DocumentPollHook>>>,
    hook_collector: Option<HookEvalCollector>,
}

impl AitherBridge {
    fn new(
        boa: Rc<BoaEngineBridge>,
        scroll_ops: Rc<RefCell<Vec<PendingScrollOp>>>,
        scroll_heights: Rc<RefCell<HashMap<String, f64>>>,
        ipc_replies: Rc<RefCell<Vec<(u64, bool, JsonValue)>>>,
        queued_events: Arc<Mutex<Vec<(String, JsonValue)>>>,
        poll_hooks: Rc<RefCell<Vec<izumo::DocumentPollHook>>>,
    ) -> Self {
        Self {
            global: None,
            storage: BTreeMap::new(),
            boa,
            scroll_ops,
            scroll_heights,
            timers: Vec::new(),
            next_timer_id: 1,
            ipc_replies,
            reply_handler: None,
            queued_events,
            event_handler: None,
            poll_hooks,
            hook_collector: None,
        }
    }
}

impl RuntimeBridge for AitherBridge {
    fn install(&mut self, global: &NativeValue) -> NativeResult<()> {
        self.global = Some(global.clone());
        for (js_name, native_name) in [
            ("__azRandomBytes", "Aither.randomBytes"),
            ("__azWriteClipboard", "Aither.writeClipboard"),
            ("__azScrollIntoView", "Aither.scrollIntoView"),
            ("__azSetScrollTop", "Aither.setScrollTop"),
            ("__azGetScrollHeight", "Aither.getScrollHeight"),
            ("__azBoaEval", "Aither.boaEval"),
            ("__azNowMs", "Aither.nowMs"),
            ("__azRegisterReplyHandler", "Aither.registerReplyHandler"),
            ("__azRegisterEventHandler", "Aither.registerEventHandler"),
            ("setTimeout", "Aither.setTimeout"),
            ("clearTimeout", "Aither.clearTimeout"),
        ] {
            global.put(js_name, NativeValue::native(native_name));
        }
        Ok(())
    }

    fn call(
        &mut self,
        _document: &mut BaseDocument,
        name: &str,
        _this: NativeValue,
        arguments: Vec<NativeValue>,
        _construct: bool,
    ) -> NativeResult<Option<NativeValue>> {
        match name {
            "Aither.registerReplyHandler" => {
                if let Some(handler) = arguments.first().cloned() {
                    self.reply_handler = Some(handler);
                }
                Ok(Some(NativeValue::Undefined))
            }
            "Aither.registerEventHandler" => {
                if let Some(handler) = arguments.first().cloned() {
                    self.event_handler = Some(handler);
                }
                Ok(Some(NativeValue::Undefined))
            }
            "Aither.nowMs" => {
                let ms = SystemTime::now()
                    .duration_since(UNIX_EPOCH)
                    .map_or(0.0, |d| d.as_secs_f64() * 1000.0);
                Ok(Some(NativeValue::Number(ms)))
            }
            "Aither.setTimeout" => {
                let Some(callback) = arguments.first().cloned() else {
                    return Ok(Some(NativeValue::Number(0.0)));
                };
                let delay_ms = match arguments.get(1) {
                    Some(NativeValue::Number(n)) if n.is_finite() && *n > 0.0 => *n as u64,
                    _ => 0,
                };
                let args = if arguments.len() > 2 {
                    arguments[2..].to_vec()
                } else {
                    Vec::new()
                };
                let id = self.next_timer_id;
                self.next_timer_id = self.next_timer_id.saturating_add(1);
                let deadline = Instant::now() + Duration::from_millis(delay_ms.min(60_000));
                self.timers.push(TimerEntry {
                    id,
                    deadline,
                    callback,
                    args,
                });
                Ok(Some(NativeValue::Number(id as f64)))
            }
            "Aither.clearTimeout" => {
                if let Some(NativeValue::Number(n)) = arguments.first() {
                    if n.is_finite() && *n >= 0.0 {
                        let id = *n as u64;
                        self.timers.retain(|entry| entry.id != id);
                    }
                }
                Ok(Some(NativeValue::Undefined))
            }
            "Aither.randomBytes" => {
                let len = match arguments.first() {
                    Some(NativeValue::Number(n))
                        if n.is_finite() && *n >= 0.0 && *n <= 65_536.0 && n.fract() == 0.0 =>
                    {
                        *n as usize
                    }
                    _ => {
                        return Err(blitz_script::native::Error::new(
                            "RangeError",
                            "random byte length must be an integer in 0..=65536",
                        ));
                    }
                };
                let mut bytes = vec![0u8; len];
                getrandom::fill(&mut bytes).map_err(|err| {
                    blitz_script::native::Error::new(
                        "OperationError",
                        format!("OS random generator failed: {err}"),
                    )
                })?;
                Ok(Some(NativeValue::array(
                    bytes
                        .into_iter()
                        .map(|b| NativeValue::Number(f64::from(b)))
                        .collect(),
                )))
            }
            "Aither.writeClipboard" => {
                // Intentionally bounded no-op in headless/bridge mode; never echoes secrets.
                Ok(Some(NativeValue::Undefined))
            }
            "Aither.scrollIntoView" => {
                if let Some(NativeValue::String(_)) = arguments.first() {
                    let selector = arguments[0].text();
                    self.scroll_ops
                        .borrow_mut()
                        .push(PendingScrollOp::ScrollIntoView(selector));
                }
                Ok(Some(NativeValue::Undefined))
            }
            "Aither.setScrollTop" => {
                if let (Some(sel), Some(NativeValue::Number(top))) =
                    (arguments.first(), arguments.get(1))
                {
                    if top.is_finite() {
                        self.scroll_ops
                            .borrow_mut()
                            .push(PendingScrollOp::SetScrollTop {
                                selector: sel.text(),
                                top: *top,
                            });
                    }
                }
                Ok(Some(NativeValue::Undefined))
            }
            "Aither.getScrollHeight" => {
                let selector = arguments.first().map(NativeValue::text).unwrap_or_default();
                let value = self
                    .scroll_heights
                    .borrow()
                    .get(&selector)
                    .copied()
                    .unwrap_or(0.0);
                Ok(Some(NativeValue::Number(value)))
            }
            "Aither.boaEval" => {
                let source = arguments.first().map(NativeValue::text).unwrap_or_default();
                let json = self.boa.eval_json(&source).map_err(|err| {
                    blitz_script::native::Error::new("SyntaxError", err)
                })?;
                Ok(Some(json_to_native(&json)))
            }
            _ => Ok(None),
        }
    }

    fn poll(
        &mut self,
        _document: &mut BaseDocument,
        waker: Option<&Waker>,
        run_timers: bool,
    ) -> NativeResult<Vec<HostJob>> {
        let mut ready = Vec::new();
        if let Some(reply_fn) = &self.reply_handler {
            for (id, ok, payload) in self.ipc_replies.borrow_mut().drain(..) {
                ready.push(HostJob {
                    callback: reply_fn.clone(),
                    this: NativeValue::Undefined,
                    args: vec![
                        NativeValue::Number(id as f64),
                        NativeValue::Bool(ok),
                        json_to_native(&payload),
                    ],
                });
            }
        }
        if let Some(event_fn) = &self.event_handler {
            if let Ok(mut guard) = self.queued_events.lock() {
                for (event, payload) in guard.drain(..) {
                    ready.push(HostJob {
                        callback: event_fn.clone(),
                        this: NativeValue::Undefined,
                        args: vec![NativeValue::string(event), json_to_native(&payload)],
                    });
                }
            }
        }
        // Also allow Izumo ScriptQueue poll hooks to deliver __IZUMO__._reply / _emit
        // during synchronous Guest::await_value polls while eval_named is on the stack.
        if let Some(global) = &self.global {
            let izumo = global.get("__IZUMO__");
            let has_hooks = !self.poll_hooks.borrow().is_empty();
            if izumo.kind() != "Undefined" && has_hooks {
                let mut hooks = std::mem::take(&mut *self.poll_hooks.borrow_mut());
                let collector = self.hook_collector.get_or_insert_with(HookEvalCollector::new);
                let cx = waker.map(Context::from_waker);
                for hook in &mut hooks {
                    let _ = hook(collector, cx.as_ref());
                }
                let mut current = self.poll_hooks.borrow_mut();
                hooks.append(&mut *current);
                *current = hooks;
                drop(current);

                for script in collector.evals.drain(..) {
                    if let Some((method, args)) = parse_izumo_hook_call(&script) {
                        let callback = izumo.get(method);
                        if callback.kind() != "Undefined" {
                            ready.push(HostJob {
                                callback,
                                this: izumo.clone(),
                                args: args.iter().map(json_to_native).collect(),
                            });
                        }
                    }
                }
            }
        }
        if run_timers && !self.timers.is_empty() {
            let now = Instant::now();
            let mut remaining = Vec::with_capacity(self.timers.len());
            for entry in self.timers.drain(..) {
                if entry.deadline <= now {
                    ready.push(HostJob {
                        callback: entry.callback,
                        this: NativeValue::Undefined,
                        args: entry.args,
                    });
                } else {
                    remaining.push(entry);
                }
            }
            self.timers = remaining;
        }
        Ok(ready)
    }

    fn has_pending_jobs(&self) -> bool {
        let now = Instant::now();
        let has_events = self
            .queued_events
            .lock()
            .map(|guard| !guard.is_empty())
            .unwrap_or(false);
        !self.ipc_replies.borrow().is_empty()
            || has_events
            || self.timers.iter().any(|t| t.deadline <= now)
    }
}

impl NativeStorageBridge for AitherBridge {
    fn storage_get(&mut self, key: &str) -> NativeResult<Option<NativeValue>> {
        Ok(self.storage.get(key).cloned())
    }

    fn storage_set(&mut self, key: &str, value: NativeValue) -> NativeResult<()> {
        self.storage.insert(key.to_owned(), value);
        Ok(())
    }

    fn storage_remove(&mut self, key: &str) -> NativeResult<()> {
        self.storage.remove(key);
        Ok(())
    }

    fn storage_clear(&mut self) -> NativeResult<()> {
        self.storage.clear();
        Ok(())
    }
}

type InnerBlitzDoc = BoundScriptDocument<Guest<AitherBridge>, GuestHost<AitherBridge>>;

pub struct AitherBlitzDocument {
    document: InnerBlitzDoc,
    boa: Rc<BoaEngineBridge>,
    poll_hooks: Rc<RefCell<Vec<izumo::DocumentPollHook>>>,
    deferred_scripts: Vec<(Arc<str>, Arc<str>)>,
    deferred_script_error: Option<String>,
    scroll_ops: Rc<RefCell<Vec<PendingScrollOp>>>,
    scroll_heights: Rc<RefCell<HashMap<String, f64>>>,
    window_waker: Option<Waker>,
}

impl AitherBlitzDocument {
    pub fn boa_bridge(&self) -> &BoaEngineBridge {
        &self.boa
    }

    pub fn defer_named_script(&mut self, source: Arc<str>, name: Arc<str>) {
        self.deferred_scripts.push((source, name));
    }

    pub fn take_deferred_script_error(&mut self) -> Option<String> {
        self.deferred_script_error.take()
    }

    fn flush_deferred_scripts(&mut self) -> bool {
        let pending = std::mem::take(&mut self.deferred_scripts);
        if pending.is_empty() {
            return false;
        }
        for (source, name) in pending {
            if let Err(err) = self.document.eval_named(&source, &name) {
                eprintln!("aitheros-shell deferred script {name} failed: {err}");
                if self.deferred_script_error.is_none() {
                    self.deferred_script_error = Some(err);
                }
            }
        }
        true
    }

    pub fn eval(&mut self, source: &str) -> Result<(), String> {
        self.document.eval(source)
    }

    pub fn eval_json(&mut self, source: &str) -> Result<JsonValue, String> {
        match self.document.eval_json(source) {
            Ok(value) => Ok(value),
            Err(native_err) => self
                .boa
                .eval_json(source)
                .map_err(|boa_err| format!("{native_err}; boa fallback: {boa_err}")),
        }
    }

    pub fn set_ipc_handler(&mut self, handler: Box<dyn Fn(String)>) {
        // Normalize integer-valued f64 request IDs (e.g. `"id":1.0` from ps-blitz-script's
        // JSON.stringify) to JSON integers so izumo::ipc (`value.as_u64()`) accepts them too.
        let normalized = Box::new(move |msg: String| {
            if let Ok(mut val) = serde_json::from_str::<JsonValue>(&msg) {
                if let Some(obj) = val.as_object_mut() {
                    if let Some(id_val) = obj.get_mut("id") {
                        if let Some(f) = id_val.as_f64() {
                            if f.is_finite() && f >= 0.0 && f.fract() == 0.0 && f <= (u64::MAX as f64) {
                                *id_val = JsonValue::from(f as u64);
                            }
                        }
                    }
                }
                if let Ok(rewritten) = serde_json::to_string(&val) {
                    handler(rewritten);
                    return;
                }
            }
            handler(msg);
        });
        let _ = self.document.set_ipc_handler(normalized);
    }

    pub fn add_poll_hook(&mut self, hook: izumo::DocumentPollHook) {
        self.poll_hooks.borrow_mut().push(hook);
    }

    pub fn diagnostic_batch(
        &self,
        console_after: u64,
        errors_after: u64,
        limit: usize,
    ) -> blitz_script::DiagnosticBatch {
        self.document
            .diagnostic_batch(console_after, errors_after, limit)
            .unwrap_or_else(|_| blitz_script::DiagnosticBatch {
                console: blitz_script::DiagnosticStreamBatch {
                    entries: Vec::new(),
                    lost: 0,
                    next_sequence: console_after,
                },
                errors: blitz_script::DiagnosticStreamBatch {
                    entries: Vec::new(),
                    lost: 0,
                    next_sequence: errors_after,
                },
            })
    }

    fn run_poll_hooks(&mut self, context: Option<&Context<'_>>) -> bool {
        let mut hooks = std::mem::take(&mut *self.poll_hooks.borrow_mut());
        let mut work = false;
        for hook in &mut hooks {
            work |= hook(self, context);
        }
        let mut current = self.poll_hooks.borrow_mut();
        hooks.append(&mut *current);
        *current = hooks;
        work
    }

    fn resolve_layout(&mut self) {
        self.document.inner_mut().resolve(0.0);
    }

    fn refresh_scroll_heights(&mut self) {
        let mut map = HashMap::new();
        {
            let doc = Document::inner(&self.document);
            if let Ok(nodes) = doc.query_selector_all("[data-az-scroll-id]") {
                let scale = doc.viewport().scale_f64();
                for node_id in nodes {
                    let Some(node) = doc.get_node(node_id) else {
                        continue;
                    };
                    let Some(el) = node.element_data() else {
                        continue;
                    };
                    let Some(sid) = el
                        .attrs()
                        .iter()
                        .find(|attr| &*attr.name.local == "data-az-scroll-id")
                        .map(|attr| &*attr.value)
                    else {
                        continue;
                    };
                    let layout = node.final_layout();
                    let client_h = (f64::from(layout.size.height)
                        - f64::from(layout.border.top)
                        - f64::from(layout.border.bottom))
                        / scale.max(1.0);
                    let max_scroll = f64::from(layout.scroll_height()) / scale.max(1.0);
                    map.insert(
                        format!("[data-az-scroll-id=\"{sid}\"]"),
                        (client_h + max_scroll).ceil(),
                    );
                }
            }
        }
        *self.scroll_heights.borrow_mut() = map;
    }

    fn apply_pending_scroll_ops(&mut self) -> bool {
        let ops: Vec<PendingScrollOp> = self.scroll_ops.borrow_mut().drain(..).collect();
        if ops.is_empty() {
            return false;
        }
        self.resolve_layout();
        let mut changed = false;
        for op in ops {
            match op {
                PendingScrollOp::ScrollIntoView(selector) => {
                    let found = Document::inner(&self.document)
                        .query_selector(&selector)
                        .ok()
                        .flatten();
                    if let Some(node_id) = found {
                        Document::inner_mut(&mut self.document).scroll_to_node(node_id);
                        changed = true;
                    }
                }
                PendingScrollOp::SetScrollTop { selector, top } => {
                    let found = Document::inner(&self.document)
                        .query_selector(&selector)
                        .ok()
                        .flatten();
                    if let Some(node_id) = found {
                        let mut doc = Document::inner_mut(&mut self.document);
                        let cur = doc
                            .get_node(node_id)
                            .map_or(0.0, |n| n.scroll_offset().y);
                        doc.scroll_node_by(node_id, 0.0, cur - top, |_| {});
                        changed = true;
                    }
                }
            }
        }
        changed
    }

    pub fn refresh_for_inspection(&mut self) {
        if let Some(waker) = self.window_waker.clone() {
            let cx = Context::from_waker(&waker);
            let _ = Document::poll(self, Some(cx));
        } else {
            let _ = Document::poll_for_settle(self, None, true);
        }
        self.apply_pending_scroll_ops();
        self.resolve_layout();
        self.refresh_scroll_heights();
    }
}

impl Document for AitherBlitzDocument {
    fn inner(&self) -> DocGuard<'_> {
        Document::inner(&self.document)
    }

    fn inner_mut(&mut self) -> DocGuardMut<'_> {
        Document::inner_mut(&mut self.document)
    }

    fn handle_ui_event(&mut self, event: UiEvent) {
        let is_wheel = matches!(event, UiEvent::Wheel(_));
        Document::handle_ui_event(&mut self.document, event);
        if is_wheel {
            self.resolve_layout();
            self.refresh_scroll_heights();
            let _ = self
                .document
                .eval("if (globalThis.__azFlushScroll) globalThis.__azFlushScroll();");
        }
    }

    fn poll(&mut self, context: Option<Context<'_>>) -> bool {
        let flushed = self.flush_deferred_scripts();
        if let Some(context) = &context {
            self.window_waker = Some(context.waker().clone());
            let mut work = flushed | self.apply_pending_scroll_ops();
            work |= self.run_poll_hooks(Some(context));
            work |= Document::poll(
                &mut self.document,
                Some(Context::from_waker(context.waker())),
            );
            work |= self.apply_pending_scroll_ops();
            self.refresh_scroll_heights();
            work
        } else {
            let mut work = flushed | self.apply_pending_scroll_ops();
            for _ in 0..16 {
                if !Document::poll_for_settle(&mut self.document, None, false) {
                    break;
                }
                work = true;
            }
            work |= self.apply_pending_scroll_ops();
            self.refresh_scroll_heights();
            if work {
                if let Some(waker) = &self.window_waker {
                    waker.wake_by_ref();
                }
            }
            work
        }
    }

    fn poll_for_settle(&mut self, context: Option<Context<'_>>, run_timers: bool) -> bool {
        let mut work = self.flush_deferred_scripts();
        work |= self.apply_pending_scroll_ops();
        work |= Document::poll_for_settle(
            &mut self.document,
            context.as_ref().map(|cx| Context::from_waker(cx.waker())),
            run_timers,
        );
        work |= self.run_poll_hooks(context.as_ref());
        work |= self.apply_pending_scroll_ops();
        self.refresh_scroll_heights();
        work
    }

    fn prepare_teardown(&mut self) {
        Document::prepare_teardown(&mut self.document);
    }

    fn dispose(self: Box<Self>) -> Arc<blitz_dom::release::Teardown> {
        let Self { document, .. } = *self;
        Document::dispose(Box::new(document))
    }

    fn set_page_visible(&mut self, visible: bool) {
        Document::set_page_visible(&mut self.document, visible);
    }

    fn freeze(&mut self) {
        Document::freeze(&mut self.document);
    }

    fn finish_restore(&mut self) {
        Document::finish_restore(&mut self.document);
    }

    fn resume(&mut self) {
        Document::resume(&mut self.document);
    }
}

impl ControlScriptBackend for AitherBlitzDocument {
    fn dispatch_dom_event(&mut self, event: DomEvent) {
        let _ = self.document.dispatch_dom_event(event);
    }

    fn handle_pointer_move_to_node(&mut self, event: BlitzPointerEvent, node: NodeId) {
        let _ = self.document.handle_pointer_move_to_node(event, node);
    }

    fn handle_ui_event_to_node(&mut self, event: UiEvent, node: NodeId) {
        let is_wheel = matches!(event, UiEvent::Wheel(_));
        let _ = self.document.handle_ui_event_to_node(event, node);
        if is_wheel {
            self.resolve_layout();
            self.refresh_scroll_heights();
            let _ = self
                .document
                .eval("if (globalThis.__azFlushScroll) globalThis.__azFlushScroll();");
        }
    }
}

const COMPATIBILITY_PRELUDE: &str = r#"
if (!globalThis.Date) {
  function pad2(n) { return String(n).padStart(2, "0"); }
  function pad3(n) { return String(n).padStart(3, "0"); }
  function formatIsoUtc(ms) {
    const t = Math.floor(Number(ms) || 0);
    const sec = Math.floor(t / 1000);
    const milli = ((t % 1000) + 1000) % 1000;
    const days = Math.floor(sec / 86400);
    const rem = ((sec % 86400) + 86400) % 86400;
    const hour = Math.floor(rem / 3600);
    const min = Math.floor((rem % 3600) / 60);
    const s = rem % 60;
    const z = days + 719468;
    const era = Math.floor((z >= 0 ? z : z - 146096) / 146097);
    const doe = z - era * 146097;
    const yoe = Math.floor((doe - Math.floor(doe / 1460) + Math.floor(doe / 36524) - Math.floor(doe / 146096)) / 365);
    const y = yoe + era * 400;
    const doy = doe - (365 * yoe + Math.floor(yoe / 4) - Math.floor(yoe / 100));
    const mp = Math.floor((5 * doy + 2) / 153);
    const d = doy - Math.floor((153 * mp + 2) / 5) + 1;
    const m = mp + (mp < 10 ? 3 : -9);
    const year = y + (m <= 2 ? 1 : 0);
    return String(year).padStart(4, "0") + "-" + pad2(m) + "-" + pad2(d) + "T" + pad2(hour) + ":" + pad2(min) + ":" + pad2(s) + "." + pad3(milli) + "Z";
  }
  class AzDate {
    constructor(value) {
      if (value === undefined) {
        this._ms = __azNowMs();
      } else if (typeof value === "number") {
        this._ms = value;
      } else {
        this._ms = __azNowMs();
      }
    }
    getTime() { return this._ms; }
    valueOf() { return this._ms; }
    toISOString() { return formatIsoUtc(this._ms); }
    toJSON() { return this.toISOString(); }
    toString() { return this.toISOString(); }
    static now() { return __azNowMs(); }
    static parse() { return __azNowMs(); }
  }
  globalThis.Date = AzDate;
}
if (!globalThis.localStorage) {
  const store = new Map();
  globalThis.localStorage = {
    getItem: function(k) { const s = String(k); return store.has(s) ? store.get(s) : null; },
    setItem: function(k, v) { store.set(String(k), String(v)); },
    removeItem: function(k) { store.delete(String(k)); },
    clear: function() { store.clear(); },
    key: function(i) { const keys = Array.from(store.keys()); return i >= 0 && i < keys.length ? keys[i] : null; },
    get length() { return store.size; }
  };
}
if (!globalThis.navigator) {
  globalThis.navigator = {
    userAgent: "AitherOS/Blitz",
    clipboard: {
      writeText: function(text) {
        __azWriteClipboard(String(text === undefined ? "" : text));
        return Promise.resolve();
      }
    }
  };
} else if (!globalThis.navigator.clipboard) {
  globalThis.navigator.clipboard = {
    writeText: function(text) {
      __azWriteClipboard(String(text === undefined ? "" : text));
      return Promise.resolve();
    }
  };
}
if (!globalThis.crypto) {
  globalThis.crypto = {
    getRandomValues: function(view) {
      const bytes = __azRandomBytes(view.byteLength);
      new Uint8Array(view.buffer, view.byteOffset, view.byteLength).set(bytes);
      return view;
    },
    randomUUID: function() {
      const b = __azRandomBytes(16);
      b[6] = (b[6] & 0x0f) | 0x40;
      b[8] = (b[8] & 0x3f) | 0x80;
      const h = Array.from(b, function(x) { return x.toString(16).padStart(2, "0"); });
      return h[0] + h[1] + h[2] + h[3] + "-" + h[4] + h[5] + "-" + h[6] + h[7] + "-" + h[8] + h[9] + "-" + h[10] + h[11] + h[12] + h[13] + h[14] + h[15];
    }
  };
}
if (!globalThis.requestAnimationFrame) {
  const rafTimers = new Map();
  let nextRafId = 1;
  globalThis.requestAnimationFrame = function(callback) {
    const id = nextRafId++;
    const handle = setTimeout(function() {
      rafTimers.delete(id);
      callback(globalThis.performance ? globalThis.performance.now() : Date.now());
    }, 16);
    rafTimers.set(id, handle);
    return id;
  };
  globalThis.cancelAnimationFrame = function(id) {
    const handle = rafTimers.get(id);
    if (handle !== undefined) {
      rafTimers.delete(id);
      clearTimeout(handle);
    }
  };
}
if (!globalThis.performance) {
  const t0 = Date.now();
  globalThis.performance = {
    timeOrigin: t0,
    now: function() { return Date.now() - t0; },
    mark: function() {},
    measure: function() {},
    getEntries: function() { return []; },
    getEntriesByType: function() { return []; },
    getEntriesByName: function() { return []; },
    clearMarks: function() {},
    clearMeasures: function() {}
  };
}
if (!globalThis.CSS) {
  globalThis.CSS = {};
}
if (!globalThis.CSS.supports) {
  globalThis.CSS.supports = function() { return false; };
}
globalThis.__AITHEROS_BLITZ__ = true;
"#;

type BuildBlitzResult = (
    AitherBlitzDocument,
    Rc<RefCell<Vec<(u64, bool, JsonValue)>>>,
    Arc<Mutex<Vec<(String, JsonValue)>>>,
);

pub fn build_aither_blitz_document(url: &str) -> Result<BuildBlitzResult, String> {
    let css = decompress_blitz_asset(BLITZ_CSS_BROTLI, BLITZ_CSS_LEN, "CSS")?;
    let html = BLITZ_SHELL_HTML.replacen(BLITZ_CSS_MARKER, &css, 1);
    let config = DocumentConfig {
        base_url: Some(url.to_owned()),
        html_parser_provider: Some(Arc::new(blitz_html::HtmlProvider)),
        ..Default::default()
    };

    let boa = Rc::new(BoaEngineBridge::new());
    let scroll_ops = Rc::new(RefCell::new(Vec::new()));
    let scroll_heights = Rc::new(RefCell::new(HashMap::new()));
    let ipc_replies = Rc::new(RefCell::new(Vec::new()));
    let queued_events = Arc::new(Mutex::new(Vec::new()));
    let poll_hooks = Rc::new(RefCell::new(Vec::new()));
    let bridge = AitherBridge::new(
        Rc::clone(&boa),
        Rc::clone(&scroll_ops),
        Rc::clone(&scroll_heights),
        Rc::clone(&ipc_replies),
        Arc::clone(&queued_events),
        Rc::clone(&poll_hooks),
    );
    let host = GuestHost(Guest::new(bridge));
    let mut document = BoundScriptDocument::new_bound_with_fetcher(
        Arc::from(html),
        config,
        host,
        EmbeddedBlitzScriptFetcher,
    )?;

    document
        .eval(COMPATIBILITY_PRELUDE)
        .map_err(|err| format!("failed to install Blitz compatibility prelude: {err}"))?;

    Ok((
        AitherBlitzDocument {
            document,
            boa,
            poll_hooks,
            deferred_scripts: Vec::new(),
            deferred_script_error: None,
            scroll_ops,
            scroll_heights,
            window_waker: None,
        },
        ipc_replies,
        queued_events,
    ))
}

fn deferred_bundle_source() -> Result<String, String> {
    let javascript = decompress_blitz_asset(BLITZ_JS_BROTLI, BLITZ_JS_LEN, "JavaScript")?;
    Ok(format!(
        "if (!globalThis.__IZUMO__ && !globalThis.__TAURI_INTERNALS__) {{\n  throw new Error('native IPC bridge is unavailable');\n}}\n{javascript}"
    ))
}

pub fn create_blitz_application_document(url: &str) -> Result<izumo::ApplicationDocument, String> {
    let (mut doc, _, _) = build_aither_blitz_document(url)?;
    // Execute only clean HTML shell preambles here. Izumo installs set_ipc_handler
    // and injects __IZUMO__ / Tauri IPC after the document factory returns and before
    // the first poll, so the SolidJS dist/ bundle is deferred until first poll.
    doc.document
        .execute_scripts()
        .map_err(|err| format!("failed to execute embedded Blitz shell scripts: {err}"))?;
    let startup = deferred_bundle_source()?;
    doc.defer_named_script(Arc::from(startup), Arc::from(BLITZ_JS_URL));
    Ok(izumo::ApplicationDocument::new(
        Box::new(doc),
        Arc::new(AitherDocumentHost),
    ))
}

pub struct AitherDocumentHost;

fn aither_document(document: &dyn Document) -> Option<&AitherBlitzDocument> {
    (document as &dyn Any).downcast_ref()
}

fn aither_document_mut(document: &mut dyn Document) -> Option<&mut AitherBlitzDocument> {
    (document as &mut dyn Any).downcast_mut()
}

#[cfg(feature = "blitz-inspector")]
fn host_error(code: &str, message: &str) -> DebugResponse {
    DebugResponse::Error(DebugError {
        code: code.to_owned(),
        message: message.to_owned(),
    })
}

impl izumo::DocumentHost for AitherDocumentHost {
    fn current_url(&self, document: &dyn Document) -> Option<Url> {
        Some(Document::inner(aither_document(document)?).url().clone())
    }

    fn eval(&self, document: &mut dyn Document, source: &str) {
        if let Some(collector) = (document as &mut dyn Any).downcast_mut::<HookEvalCollector>() {
            collector.evals.push(source.to_owned());
            return;
        }
        if let Some(doc) = aither_document_mut(document) {
            if let Err(err) = doc.eval(source) {
                eprintln!("aitheros-shell blitz eval failed: {err}");
            }
        }
    }

    fn eval_json(&self, document: &mut dyn Document, source: &str) -> Result<JsonValue, String> {
        aither_document_mut(document)
            .ok_or_else(|| String::from("document is not owned by AitherOS"))?
            .eval_json(source)
    }

    fn set_ipc_handler(&self, document: &mut dyn Document, handler: Box<dyn Fn(String)>) {
        if let Some(doc) = aither_document_mut(document) {
            doc.set_ipc_handler(handler);
        }
    }

    fn add_poll_hook(&self, document: &mut dyn Document, hook: izumo::DocumentPollHook) {
        if let Some(doc) = aither_document_mut(document) {
            doc.add_poll_hook(hook);
        }
    }

    #[cfg(feature = "blitz-inspector")]
    fn service_debug_controller(
        &self,
        _document: &mut dyn Document,
        _controller: &mut blitz_script::DebugController,
        _animation_time: f64,
    ) -> bool {
        false
    }

    #[cfg(feature = "blitz-inspector")]
    fn agent(
        &self,
        document: &mut dyn Document,
        control: &mut blitz_control_protocol::in_process::DocumentControl,
        request: blitz_control_protocol::AgentControlRequest,
    ) -> DebugResponse {
        match aither_document_mut(document) {
            Some(doc) => {
                if matches!(
                    request,
                    blitz_control_protocol::AgentControlRequest::Inspect { .. }
                        | blitz_control_protocol::AgentControlRequest::Condense { .. }
                ) {
                    doc.refresh_for_inspection();
                }
                control.agent(doc, request)
            }
            None => host_error("unsupportedDocument", "document is not owned by AitherOS"),
        }
    }

    #[cfg(feature = "blitz-inspector")]
    fn diagnostics(
        &self,
        document: &mut dyn Document,
        control: &mut blitz_control_protocol::in_process::DocumentControl,
        request: blitz_control_protocol::DiagnosticsRequest,
    ) -> DebugResponse {
        use blitz_control_protocol::{DiagnosticsRequest, RevisionSet, SnapshotRequest};
        let Some(doc) = aither_document_mut(document) else {
            return host_error("unsupportedDocument", "document is not owned by AitherOS");
        };
        doc.refresh_for_inspection();
        match request {
            DiagnosticsRequest::Observe { .. } => DebugResponse::Ack,
            DiagnosticsRequest::Capture(req) => match control.capture(doc, req) {
                Ok(image) => DebugResponse::Captured(image),
                Err(err) => DebugResponse::Error(err),
            },
            DiagnosticsRequest::Snapshot(req) => {
                let revision = control.next_revision();
                match blitz_control_protocol::document::snapshot_document(doc, req, revision) {
                    Ok(snapshot) => DebugResponse::Snapshot(snapshot),
                    Err(err) => DebugResponse::Error(err),
                }
            }
            DiagnosticsRequest::Metrics => {
                let revision = control.next_revision();
                match blitz_control_protocol::document::snapshot_document(
                    doc,
                    SnapshotRequest {
                        include_dom: false,
                        include_layout: false,
                        include_computed_style: false,
                        node_ids: Vec::new(),
                    },
                    revision,
                ) {
                    Ok(snapshot) => DebugResponse::Metrics(snapshot.metrics),
                    Err(err) => DebugResponse::Error(err),
                }
            }
            DiagnosticsRequest::WaitForIdle => {
                match blitz_control_protocol::in_process::settle(doc) {
                    Ok(()) => DebugResponse::Idle(RevisionSet {
                        document: control.revision(),
                        style: control.revision(),
                        layout: control.revision(),
                        paint: control.revision(),
                    }),
                    Err(err) => DebugResponse::Error(err),
                }
            }
            DiagnosticsRequest::Evaluate { script } => match doc.eval_json(&script) {
                Ok(value) => DebugResponse::Evaluated(value),
                Err(message) => host_error("scriptError", &message),
            },
            _ => host_error(
                "unsupportedRequest",
                "diagnostics operation is not supported by AitherDocumentHost",
            ),
        }
    }

    #[cfg(feature = "blitz-inspector")]
    fn diagnostic_batch(
        &self,
        document: &dyn Document,
        console_after: u64,
        errors_after: u64,
        limit: usize,
    ) -> blitz_script::DiagnosticBatch {
        aither_document(document)
            .map(|doc| doc.diagnostic_batch(console_after, errors_after, limit))
            .unwrap_or_else(|| blitz_script::DiagnosticBatch {
                console: blitz_script::DiagnosticStreamBatch {
                    entries: Vec::new(),
                    lost: 0,
                    next_sequence: console_after,
                },
                errors: blitz_script::DiagnosticStreamBatch {
                    entries: Vec::new(),
                    lost: 0,
                    next_sequence: errors_after,
                },
            })
    }
}

const HEADLESS_TAURI_IPC_SHIM: &str = r#"
(function(global) {
  const pending = new Map();
  const callbacks = new Map();
  let nextReqId = 1;
  let nextCbId = 1;
  let nextEventId = 1;
  const listeners = new Map();

  global.__aitherHeadlessReply = function(id, ok, payload) {
    const entry = pending.get(id);
    if (!entry) return;
    pending.delete(id);
    if (ok) entry.resolve(payload);
    else entry.reject(payload);
  };
  if (typeof __azRegisterReplyHandler === "function") {
    __azRegisterReplyHandler(global.__aitherHeadlessReply);
  }

  global.__aitherHeadlessEmit = function(event, payload) {
    const entries = listeners.get(event);
    if (!entries) return;
    const snapshot = [];
    entries.forEach(function(cbId, eventId) {
      snapshot.push([eventId, cbId]);
    });
    for (let i = 0; i < snapshot.length; i++) {
      const eventId = snapshot[i][0];
      const cbId = snapshot[i][1];
      const entry = callbacks.get(cbId);
      if (!entry || typeof entry.cb !== "function") continue;
      if (entry.once) {
        callbacks.delete(cbId);
        entries.delete(eventId);
      }
      try {
        entry.cb({ event: event, id: eventId, payload: payload });
      } catch (err) {
        if (global.console && typeof global.console.error === "function") {
          global.console.error("headless event listener failed", err);
        }
      }
    }
  };
  if (typeof __azRegisterEventHandler === "function") {
    __azRegisterEventHandler(global.__aitherHeadlessEmit);
  }

  global.__TAURI_EVENT_PLUGIN_INTERNALS__ = {
    unregisterListener: function(event, eventId) {
      const set = listeners.get(event);
      if (set) {
        set.delete(eventId);
        if (set.size === 0) listeners.delete(event);
      }
    }
  };

  global.__TAURI_INTERNALS__ = {
    transformCallback: function(cb, once) {
      const id = nextCbId++;
      callbacks.set(id, { cb: cb, once: Boolean(once) });
      return id;
    },
    invoke: function(cmd, args) {
      if (cmd === "plugin:event|listen") {
        const event = args && args.event ? String(args.event) : "";
        const handlerId = args ? args.handler : undefined;
        const eventId = nextEventId++;
        if (event && handlerId !== undefined) {
          let map = listeners.get(event);
          if (!map) {
            map = new Map();
            listeners.set(event, map);
          }
          map.set(eventId, handlerId);
        }
        return Promise.resolve(eventId);
      }
      if (cmd === "plugin:event|unlisten") {
        const event = args && args.event ? String(args.event) : "";
        const eventId = args ? args.eventId : undefined;
        if (event && eventId !== undefined) {
          global.__TAURI_EVENT_PLUGIN_INTERNALS__.unregisterListener(event, eventId);
        }
        return Promise.resolve(null);
      }
      const id = nextReqId++;
      return new Promise(function(resolve, reject) {
        pending.set(id, { resolve: resolve, reject: reject });
        global.ipc.postMessage(JSON.stringify({
          id: id,
          cmd: cmd,
          args: args === undefined ? {} : args
        }));
      });
    },
    convertFileSrc: function(path) { return path; }
  };
})(window);
"#;

/// Boots the compiled SolidJS `dist/` bundle inside `AitherBlitzDocument` with an in-process
/// headless Tauri IPC bridge wired to `backend`, ready for `blitz-control-protocol` `Inspect`/`Act`.
pub fn boot_headless_document_for_control(
    backend: Arc<ShellBackend>,
) -> Result<AitherBlitzDocument, String> {
    let (mut doc, queued_replies, queued_events) =
        build_aither_blitz_document("tauri://localhost/index.html")?;
    doc.document
        .execute_scripts()
        .map_err(|err| format!("failed to execute embedded Blitz shell scripts: {err}"))?;

    let queued_for_ipc = Rc::clone(&queued_replies);
    let backend_for_ipc = Arc::clone(&backend);

    doc.set_ipc_handler(Box::new(move |msg: String| {
        let Ok(parsed) = serde_json::from_str::<JsonValue>(&msg) else {
            return;
        };
        let Some(id) = parsed.get("id").and_then(|v| {
            v.as_u64().or_else(|| {
                v.as_f64()
                    .filter(|f| f.is_finite() && *f >= 0.0 && f.fract() == 0.0)
                    .map(|f| f as u64)
            })
        }) else {
            return;
        };
        let cmd = parsed.get("cmd").and_then(|v| v.as_str()).unwrap_or("");
        let args = parsed.get("args").cloned().unwrap_or(JsonValue::Null);
        match dispatch_json_command(&backend_for_ipc, cmd, &args) {
            Ok(val) => queued_for_ipc.borrow_mut().push((id, true, val)),
            Err(err) => queued_for_ipc
                .borrow_mut()
                .push((id, false, JsonValue::String(err))),
        }
    }));

    let events_for_emitter = Arc::clone(&queued_events);
    backend.set_event_emitter(Arc::new(move |event, payload| {
        if let Ok(mut guard) = events_for_emitter.lock() {
            guard.push((event.to_owned(), payload));
        }
    }));

    doc.eval(HEADLESS_TAURI_IPC_SHIM)
        .map_err(|err| format!("failed to install headless Tauri IPC shim: {err}"))?;
    let startup = deferred_bundle_source()?;
    doc.defer_named_script(Arc::from(startup), Arc::from(BLITZ_JS_URL));

    // Drain deferred bundle execution and any remaining microtasks/timers cleanly.
    for _ in 0..32 {
        let work = Document::poll_for_settle(&mut doc, None, true);
        if let Some(err) = doc.take_deferred_script_error() {
            return Err(format!("failed to execute compiled dist/ bundle: {err}"));
        }
        if !work && !doc.document.has_pending_jobs() {
            break;
        }
    }

    doc.refresh_for_inspection();
    Ok(doc)
}

#[cfg(test)]
mod tests {
    use super::*;
    use aitheros_shell_core::{ShellPaths, seed_sample_decisions};
    use blitz_control_protocol::in_process::DocumentControl;
    use blitz_control_protocol::{AgentAction, AgentControlRequest, SemanticNode};
    #[cfg(feature = "blitz-inspector")]
    use izumo::DocumentHost;

    #[test]
    fn boa_engine_executes_es2023_expressions() {
        let boa = BoaEngineBridge::new();
        let val = boa
            .eval_json(
                r#"
                (() => {
                  const arr = [1, 4, 9, 16];
                  const lastEven = arr.findLast((x) => x % 2 === 0);
                  class Counter {
                    #value = 10;
                    inc(n) { this.#value += n; return this.#value; }
                  }
                  const c = new Counter();
                  return { lastEven, count: c.inc(lastEven) };
                })()
                "#,
            )
            .expect("boa ES2023+ eval");
        assert_eq!(val["lastEven"], serde_json::json!(16));
        assert_eq!(val["count"], serde_json::json!(26));
    }

    #[test]
    fn headless_blitz_document_mounts_solid_dist_and_switches_views_via_control_protocol() {
        std::thread::Builder::new()
            .stack_size(16 * 1024 * 1024)
            .spawn(|| {
                headless_blitz_document_mounts_solid_dist_inner();
            })
            .expect("spawn 16MB stack test thread")
            .join()
            .expect("test thread panicked");
    }

    fn headless_blitz_document_mounts_solid_dist_inner() {
        let dir = tempfile::tempdir().expect("tempdir");
        let paths = ShellPaths::from_roots(dir.path().join("aither"), dir.path().join("awnix"));
        seed_sample_decisions(&paths).expect("seed decisions");
        let backend = Arc::new(ShellBackend::new(paths));

        let mut doc = boot_headless_document_for_control(Arc::clone(&backend))
            .expect("boot headless SolidJS dist/");

        // Verify BoaEngineBridge is also callable from inside the native Blitz guest.
        let boa_res = doc
            .eval_json(r#"__azBoaEval("[2, 4, 6].findLast(x => x < 6)")"#)
            .expect("guest __azBoaEval");
        assert_eq!(boa_res, serde_json::json!(4));

        // Print any SolidJS runtime errors if mounting failed.
        let batch = doc.diagnostic_batch(0, 0, 100);
        assert!(
            batch.errors.entries.is_empty(),
            "unexpected runtime errors during SolidJS boot: {:?}",
            batch.errors.entries
        );

        let mut control = DocumentControl::new();
        let inspect_1 = control.agent(
            &mut doc,
            AgentControlRequest::Inspect {
                root: None,
                max_depth: 0,
            },
        );
        let snapshot_1 = match inspect_1 {
            DebugResponse::AgentSnapshot(s) => s,
            other => panic!("expected AgentSnapshot, got {other:?}"),
        };

        let find_by_dom_or_name = |nodes: &[SemanticNode], dom_id: &str, name: &str| -> Option<u64> {
            nodes
                .iter()
                .find(|n| {
                    n.dom_id.as_deref() == Some(dom_id)
                        || n.name == name
                        || n.name.contains(name)
                })
                .map(|n| n.id)
        };

        // Decisions view should be active initially and show our seeded decision card.
        assert!(
            snapshot_1.nodes.iter().any(|n| {
                n.name.contains("Keep Fusion policy pinned")
                    || n.dom_id.as_deref() == Some("decision-card-d-sovereign-route")
            }),
            "expected Decisions view content in initial Inspect snapshot; got {} nodes: {:?}\nconsole={:?}\nerrors={:?}",
            snapshot_1.nodes.len(),
            snapshot_1
                .nodes
                .iter()
                .map(|n| (&n.role, &n.name, &n.dom_id))
                .collect::<Vec<_>>(),
            batch.console.entries,
            batch.errors.entries
        );

        // Click "Rolodex" navigation button via blitz-control-protocol.
        let rolodex_btn = find_by_dom_or_name(&snapshot_1.nodes, "nav-rolodex", "Rolodex")
            .expect("Rolodex nav button should exist in semantic tree");
        let act_res = control.agent(
            &mut doc,
            AgentControlRequest::Act(AgentAction::Click {
                node_id: rolodex_btn,
            }),
        );
        assert!(
            matches!(act_res, DebugResponse::Ack),
            "expected Ack on Rolodex click, got {act_res:?}"
        );
        doc.refresh_for_inspection();

        let inspect_2 = control.agent(
            &mut doc,
            AgentControlRequest::Inspect {
                root: None,
                max_depth: 0,
            },
        );
        let snapshot_2 = match inspect_2 {
            DebugResponse::AgentSnapshot(s) => s,
            other => panic!("expected AgentSnapshot after click, got {other:?}"),
        };
        assert!(
            snapshot_2.nodes.iter().any(|n| {
                n.name.contains("Fusion Center") || n.name.contains("AitherOne Office")
            }),
            "expected Rolodex view content after Act(Click)"
        );

        // Click "Workspaces" navigation button and verify Workspace Switcher renders.
        let wks_btn = find_by_dom_or_name(&snapshot_2.nodes, "nav-workspace", "Workspaces")
            .expect("Workspaces nav button should exist");
        assert!(matches!(
            control.agent(
                &mut doc,
                AgentControlRequest::Act(AgentAction::Click { node_id: wks_btn })
            ),
            DebugResponse::Ack
        ));
        doc.refresh_for_inspection();

        let inspect_3 = control.agent(
            &mut doc,
            AgentControlRequest::Inspect {
                root: None,
                max_depth: 0,
            },
        );
        let snapshot_3 = match inspect_3 {
            DebugResponse::AgentSnapshot(s) => s,
            other => panic!("expected AgentSnapshot for Workspaces, got {other:?}"),
        };
        assert!(
            snapshot_3.nodes.iter().any(|n| {
                n.name.contains("GargBot") || n.name.contains("UprizeOS")
            }),
            "expected Workspace Switcher content after Act(Click)"
        );
    }

    #[cfg(unix)]
    #[test]
    fn live_blitz_control_protocol_socket_server_client_roundtrip() {
        use std::sync::mpsc;

        let dir = tempfile::tempdir().expect("tempdir");
        let paths = ShellPaths::from_roots(dir.path().join("aither"), dir.path().join("awnix"));
        seed_sample_decisions(&paths).expect("seed decisions");
        let backend = Arc::new(ShellBackend::new(paths));

        let (req_tx, req_rx) = mpsc::channel::<(
            blitz_control_protocol::server::ControlBridgeRequest,
            Arc<blitz_control_protocol::latest::Once<DebugResponse>>,
        )>();

        let bridge: blitz_control_protocol::server::ControlBridge = Arc::new(move |request| {
            let response = blitz_control_protocol::latest::Once::new();
            let _ = req_tx.send((request, Arc::clone(&response)));
            response
        });

        let (ready_tx, ready_rx) = mpsc::channel::<Result<std::path::PathBuf, String>>();
        let (stop_tx, stop_rx) = mpsc::channel::<()>();

        let doc_thread = std::thread::Builder::new()
            .stack_size(16 * 1024 * 1024)
            .spawn(move || {
            let mut doc = match boot_headless_document_for_control(backend) {
                Ok(doc) => doc,
                Err(err) => {
                    let _ = ready_tx.send(Err(err));
                    return;
                }
            };
            let server = match blitz_control_protocol::server::AgentControlServer::start(
                bridge,
                blitz_control_protocol::server::Host {
                    name: "aitheros-shell-test".into(),
                    version: env!("CARGO_PKG_VERSION").into(),
                    diagnostics: true,
                },
            ) {
                Ok(s) => s,
                Err(err) => {
                    let _ = ready_tx.send(Err(err.to_string()));
                    return;
                }
            };
            let _ = ready_tx.send(Ok(server.socket_path().to_path_buf()));

            let mut control = DocumentControl::new();
            loop {
                if stop_rx.try_recv().is_ok() {
                    break;
                }
                match req_rx.recv_timeout(std::time::Duration::from_millis(20)) {
                    Ok((req, reply)) => {
                        let resp = match req {
                            blitz_control_protocol::server::ControlBridgeRequest::Agent(agent_req) => {
                                if matches!(
                                    agent_req,
                                    AgentControlRequest::Inspect { .. }
                                        | AgentControlRequest::Condense { .. }
                                ) {
                                    doc.refresh_for_inspection();
                                }
                                let out = control.agent(&mut doc, agent_req);
                                doc.refresh_for_inspection();
                                out
                            }
                            blitz_control_protocol::server::ControlBridgeRequest::Diagnostics(diag_req) => {
                                AitherDocumentHost.diagnostics(&mut doc, &mut control, diag_req)
                            }
                            blitz_control_protocol::server::ControlBridgeRequest::Targeted(_) => {
                                host_error("unsupportedRequest", "targeted control unused in test")
                            }
                        };
                        reply.fill(resp);
                    }
                    Err(mpsc::RecvTimeoutError::Timeout) => {}
                    Err(mpsc::RecvTimeoutError::Disconnected) => break,
                }
            }
            drop(server);
        })
        .expect("spawn socket doc thread");

        let socket_path = ready_rx
            .recv()
            .expect("server startup channel")
            .expect("start AgentControlServer");

        nagoya::block_on(async {
            let mut client =
                blitz_control_protocol::client::Client::connect(&socket_path)
                    .await
                    .expect("connect blitz_control_protocol Client");
            let _ = client.initialize().await.expect("MCP initialize");

            let ans1 = client
                .agent(&AgentControlRequest::Inspect {
                    root: None,
                    max_depth: 0,
                })
                .await
                .expect("socket inspect #1");
            let snap1 = match ans1.response {
                DebugResponse::AgentSnapshot(s) => s,
                other => panic!("expected AgentSnapshot, got {other:?}"),
            };
            let settings_btn = snap1
                .nodes
                .iter()
                .find(|n| n.dom_id.as_deref() == Some("nav-settings") || n.name.contains("Settings"))
                .map(|n| n.id)
                .expect("Settings button in socket Inspect");

            let act_ans = client
                .agent(&AgentControlRequest::Act(AgentAction::Click {
                    node_id: settings_btn,
                }))
                .await
                .expect("socket Act(Click Settings)");
            assert!(matches!(act_ans.response, DebugResponse::Ack));

            let ans2 = client
                .agent(&AgentControlRequest::Inspect {
                    root: None,
                    max_depth: 0,
                })
                .await
                .expect("socket inspect #2");
            let snap2 = match ans2.response {
                DebugResponse::AgentSnapshot(s) => s,
                other => panic!("expected AgentSnapshot #2, got {other:?}"),
            };
            assert!(
                snap2.nodes.iter().any(|n| {
                    n.name.contains("DarkGlass") || n.name.contains("Aitherium Obsidian")
                }),
                "expected Settings view content after socket Act(Click)"
            );
        });

        let _ = stop_tx.send(());
        doc_thread.join().expect("doc thread join");
    }

    #[test]
    fn deferred_dist_bundle_waits_for_izumo_ipc_and_uses_native_bridge_on_first_poll() {
        std::thread::Builder::new()
            .stack_size(16 * 1024 * 1024)
            .spawn(|| {
                deferred_dist_bundle_waits_for_izumo_ipc_inner();
            })
            .expect("spawn 16MB stack test thread")
            .join()
            .expect("test thread panicked");
    }

    fn deferred_dist_bundle_waits_for_izumo_ipc_inner() {
        let dir = tempfile::tempdir().expect("tempdir");
        let paths = ShellPaths::from_roots(dir.path().join("aither"), dir.path().join("awnix"));
        seed_sample_decisions(&paths).expect("seed decisions");
        let backend = Arc::new(ShellBackend::new(paths));

        let mut app_doc = create_blitz_application_document("tauri://localhost/index.html")
            .expect("create_blitz_application_document");

        // SolidJS dist/ must NOT have mounted yet before izumo attaches IPC.
        let mounted_before_ipc = app_doc
            .host
            .eval_json(
                &mut *app_doc.document,
                "Boolean(document.getElementById('aitheros-shell-root'))",
            )
            .expect("eval_json before IPC");
        assert_eq!(
            mounted_before_ipc,
            serde_json::json!(false),
            "dist/ bundle executed before IPC was attached"
        );

        // Simulate izumo::attach_ipc_handler ordering: install set_ipc_handler + __IZUMO__ AFTER
        // create_blitz_application_document returns and BEFORE first poll.
        let invoked_cmds = Arc::new(Mutex::new(Vec::<String>::new()));
        let pending_replies = Arc::new(Mutex::new(Vec::<(u64, bool, JsonValue)>::new()));
        let invoked_for_ipc = Arc::clone(&invoked_cmds);
        let replies_for_ipc = Arc::clone(&pending_replies);
        let backend_for_ipc = Arc::clone(&backend);

        app_doc.host.set_ipc_handler(
            &mut *app_doc.document,
            Box::new(move |msg: String| {
                let Ok(parsed) = serde_json::from_str::<JsonValue>(&msg) else {
                    return;
                };
                let Some(id) = parsed.get("id").and_then(|v| {
                    v.as_u64().or_else(|| {
                        v.as_f64()
                            .filter(|f| f.is_finite() && *f >= 0.0 && f.fract() == 0.0)
                            .map(|f| f as u64)
                    })
                }) else {
                    return;
                };
                let cmd = parsed.get("cmd").and_then(|v| v.as_str()).unwrap_or("");
                invoked_for_ipc.lock().unwrap().push(cmd.to_owned());
                let args = parsed.get("args").cloned().unwrap_or(JsonValue::Null);
                let reply = match dispatch_json_command(&backend_for_ipc, cmd, &args) {
                    Ok(val) => (id, true, val),
                    Err(err) => (id, false, JsonValue::String(err)),
                };
                replies_for_ipc.lock().unwrap().push(reply);
            }),
        );

        let replies_for_hook = Arc::clone(&pending_replies);
        let hook_host = Arc::clone(&app_doc.host);
        app_doc.host.add_poll_hook(
            &mut *app_doc.document,
            Box::new(move |doc, _cx| {
                let drained: Vec<_> = replies_for_hook.lock().unwrap().drain(..).collect();
                if drained.is_empty() {
                    return false;
                }
                for (id, ok, payload) in drained {
                    let payload_json = serde_json::to_string(&payload).unwrap_or_else(|_| "null".into());
                    let call = format!("window.__IZUMO__._reply({id},{ok},{payload_json});");
                    hook_host.eval(doc, &call);
                }
                true
            }),
        );

        app_doc.host.eval(
            &mut *app_doc.document,
            r#"
(function(global) {
  const pending = new Map();
  const listeners = new Map();
  let nextReq = 1;
  let nextListener = 1;
  global.__IZUMO__ = {
    invoke: function(cmd, args) {
      const id = nextReq++;
      return new Promise(function(resolve, reject) {
        pending.set(id, { resolve: resolve, reject: reject });
        global.ipc.postMessage(JSON.stringify({ cmd: cmd, id: id, args: args === undefined ? {} : args }));
      });
    },
    listen: function(event, cb) {
      const id = nextListener++;
      let map = listeners.get(event);
      if (!map) { map = new Map(); listeners.set(event, map); }
      map.set(id, cb);
      return Promise.resolve(function() { map.delete(id); });
    },
    _reply: function(id, ok, payload) {
      const req = pending.get(id);
      if (!req) return;
      pending.delete(id);
      if (ok) req.resolve(payload); else req.reject(payload);
    },
    _emit: function(event, payload) {
      const map = listeners.get(event);
      if (!map) return;
      for (const pair of Array.from(map.entries())) {
        const id = pair[0];
        const cb = pair[1];
        cb({ event: event, id: id, payload: payload });
      }
    }
  };
})(window);
"#,
        );

        // Drive polls; deferred bundle executes on first poll after __IZUMO__ is installed.
        for _ in 0..32 {
            let work = Document::poll_for_settle(&mut *app_doc.document, None, true);
            if !work && pending_replies.lock().unwrap().is_empty() {
                break;
            }
        }

        let diag = aither_document(&*app_doc.document)
            .expect("aither doc")
            .diagnostic_batch(0, 0, 50);
        let deferred_err = aither_document_mut(&mut *app_doc.document)
            .expect("aither doc mut")
            .take_deferred_script_error();

        let mut control = DocumentControl::new();
        let snap = match app_doc.host.agent(
            &mut *app_doc.document,
            &mut control,
            AgentControlRequest::Inspect {
                root: None,
                max_depth: 0,
            },
        ) {
            DebugResponse::AgentSnapshot(s) => s,
            other => panic!("expected AgentSnapshot after deferred boot, got {other:?}"),
        };

        let cmds = invoked_cmds.lock().unwrap().clone();
        assert!(
            cmds.iter().any(|c| c == "get_runtime_capabilities"),
            "expected get_runtime_capabilities via __IZUMO__ IPC, got {cmds:?}; deferred_err={deferred_err:?}; diag_errors={:?}",
            diag.errors.entries
        );
        assert!(
            cmds.iter().any(|c| c == "get_deck_state"),
            "expected get_deck_state via __IZUMO__ IPC, got {cmds:?}"
        );
        assert!(
            snap.nodes.iter().any(|n| n.name == "blitz"),
            "expected live 'blitz' runtime badge (not 'browser' fallback); deferred_err={deferred_err:?}; cmds={cmds:?}; diag_errors={:?}; nodes={:?}",
            diag.errors.entries,
            snap.nodes.iter().map(|n| (&n.role, &n.name, &n.dom_id)).collect::<Vec<_>>()
        );
        assert!(
            snap.nodes.iter().any(|n| n.name.contains("Keep Fusion policy pinned")),
            "expected seeded decision card rendered via __IZUMO__ IPC"
        );
    }

    #[test]
    fn headless_event_emission_delivers_workspace_changed_and_deck_updated_to_listeners() {
        std::thread::Builder::new()
            .stack_size(16 * 1024 * 1024)
            .spawn(|| {
                headless_event_emission_inner();
            })
            .expect("spawn 16MB stack test thread")
            .join()
            .expect("test thread panicked");
    }

    fn headless_event_emission_inner() {
        let dir = tempfile::tempdir().expect("tempdir");
        let paths = ShellPaths::from_roots(dir.path().join("aither"), dir.path().join("awnix"));
        seed_sample_decisions(&paths).expect("seed decisions");
        let backend = Arc::new(ShellBackend::new(paths));

        let mut doc = boot_headless_document_for_control(Arc::clone(&backend))
            .expect("boot headless SolidJS dist/");

        // Subscribe JS listeners directly via plugin:event|listen to verify payload delivery.
        doc.eval(
            r#"
globalThis.__capturedEvents = { workspace: [], deck: [], chunk: [] };
(function() {
  const internals = window.__TAURI_INTERNALS__;
  internals.invoke("plugin:event|listen", {
    event: "workspace_changed",
    target: { kind: "Any" },
    handler: internals.transformCallback(function(ev) {
      globalThis.__capturedEvents.workspace.push(ev.payload);
    }, false)
  });
  internals.invoke("plugin:event|listen", {
    event: "deck_updated",
    target: { kind: "Any" },
    handler: internals.transformCallback(function(ev) {
      globalThis.__capturedEvents.deck.push(ev.payload);
    }, false)
  });
  internals.invoke("plugin:event|listen", {
    event: "chat_chunk",
    target: { kind: "Any" },
    handler: internals.transformCallback(function(ev) {
      globalThis.__capturedEvents.chunk.push(ev.payload);
    }, false)
  });
})();
"#,
        )
        .expect("subscribe listeners");

        // Mutate workspace and decision deck through ShellBackend (same path as Tauri/Izumo commands).
        let garg = backend
            .list_workspaces()
            .expect("list_workspaces")
            .into_iter()
            .find(|w| w.tenant_id == "tnt_garg")
            .expect("garg workspace");
        backend.switch_workspace(garg).expect("switch_workspace");
        backend
            .answer("d-sovereign-route", "keep_sovereign", None)
            .expect("answer decision");
        backend.emit_chat_chunk("msg-stream-1", "hello ", Some("aitherzeal-35b"), false, None);

        for _ in 0..8 {
            if !Document::poll_for_settle(&mut doc, None, true) && !doc.document.has_pending_jobs() {
                break;
            }
        }
        doc.refresh_for_inspection();

        let diag = doc.diagnostic_batch(0, 0, 50);
        let last_err = doc.document.last_error().map(str::to_owned);
        let captured = doc
            .eval_json("globalThis.__capturedEvents")
            .expect("read __capturedEvents");
        assert_eq!(
            captured["workspace"][0]["tenant_id"],
            serde_json::json!("tnt_garg"),
            "workspace_changed event payload mismatch: {captured}; last_err={last_err:?}; diag_errors={:?}",
            diag.errors.entries
        );
        assert_eq!(
            captured["deck"][0]["openCount"],
            serde_json::json!(1),
            "deck_updated event payload mismatch: {captured}"
        );
        assert_eq!(
            captured["chunk"][0]["messageId"],
            serde_json::json!("msg-stream-1"),
            "chat_chunk event payload mismatch: {captured}; last_err={last_err:?}; diag_errors={:?}",
            diag.errors.entries
        );

        // Also confirm the SolidJS UI listener reacted to workspace_changed by updating topbar brand.
        let mut control = DocumentControl::new();
        let snap = match control.agent(
            &mut doc,
            AgentControlRequest::Inspect {
                root: None,
                max_depth: 0,
            },
        ) {
            DebugResponse::AgentSnapshot(s) => s,
            other => panic!("expected AgentSnapshot, got {other:?}"),
        };
        assert!(
            snap.nodes.iter().any(|n| n.name == "GargBot" || n.name == "tnt_garg"),
            "expected SolidJS topbar to react to workspace_changed event"
        );
    }
}
