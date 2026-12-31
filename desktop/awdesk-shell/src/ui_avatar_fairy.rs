/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! 3D VRM Avatar, Winged Fairy & Unified Radial Stage lifecycle (`awdesk-shell`).

use crate::daemon::{resolve_desk_dist_dir, save_persisted_state, ShellState};
use crate::ui_gui::{spawn_surface, ManagedSurface, UserEvent};
use crate::win32_ops;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use tao::dpi::{PhysicalPosition, PhysicalSize};
use tao::event_loop::{EventLoopProxy, EventLoopWindowTarget};

pub(crate) struct AvatarFairyState {
    pub(crate) radial_open: bool,
    pub(crate) avatar_visible: bool,
    pub(crate) fairy_visible: bool,
    pub(crate) avatar_docked: bool,
    #[cfg(windows)]
    pub(crate) avatar_click_through: bool,
    pub(crate) avatar_boxes: Vec<(f64, f64, f64, f64)>,
    pub(crate) avatar_js_interactive: Option<(f64, f64, bool)>,
    pub(crate) last_cursor_local: Option<(f64, f64)>,
    pub(crate) av_x_phys: i32,
    pub(crate) av_y_phys: i32,
    pub(crate) radial_bounds: (i32, i32, i32, i32),
    /// (mon_x, top_limit_y, mon_right, work_bottom) for clamping avatar zoom/position on-screen.
    pub(crate) work_bounds: (i32, i32, i32, i32),
}

/// Parses zoom scroll delta from either `{ delta }` (up = positive) or Web `{ deltaY }` (up = negative).
pub(crate) fn parse_zoom_delta(v: &Value) -> f64 {
    v.get("delta")
        .and_then(|x| x.as_f64())
        .or_else(|| v.get("deltaY").and_then(|x| x.as_f64()).map(|y| -y))
        .unwrap_or(0.0)
}

/// Pure per-pixel + tight-silhouette hit-test for the transparent 3D Avatar window.
/// Never falls back to a static full-window rectangle when `boxes` is empty so
/// empty/transparent background pixels are always genuinely click-through.
#[allow(dead_code)]
pub(crate) fn compute_avatar_hit(
    lx: f64,
    ly: f64,
    lw: f64,
    lh: f64,
    boxes: &[(f64, f64, f64, f64)],
    js_interactive: Option<(f64, f64, bool)>,
) -> bool {
    if lx < 0.0 || ly < 0.0 || lx > lw || ly > lh {
        return false;
    }
    if let Some((jx, jy, true)) = js_interactive {
        if (lx - jx).hypot(ly - jy) <= 8.0 {
            return true;
        }
    }
    if boxes.is_empty() {
        return false;
    }
    const PAD: f64 = 8.0;
    let in_silhouette = boxes.iter().any(|(bx, by, bw, bh)| {
        lx >= bx - PAD && lx <= bx + bw + PAD && ly >= by - PAD && ly <= by + bh + PAD
    });
    if !in_silhouette {
        return false;
    }
    if let Some((jx, jy, false)) = js_interactive {
        if (lx - jx).hypot(ly - jy) <= 4.0 {
            return false;
        }
    }
    true
}

/// Pure visibility resolver for Avatar + Fairy companion windows.
/// When `has_desk_vrm` is `false` (no 3D VRM dist stage mounted), never show the fallback
/// `/avatar` orb alongside `/fairy` — keep ONE clean single companion (`fairy_orb`).
pub(crate) fn resolve_companion_visibility(
    mode: &str,
    has_desk_vrm: bool,
    docked: bool,
) -> (bool, bool) {
    if docked {
        return (false, false);
    }
    if !has_desk_vrm {
        return (false, true);
    }
    match mode.trim().to_ascii_lowercase().as_str() {
        "avatar" => (true, false),
        "fairy" => (false, true),
        _ => (true, true),
    }
}

pub(crate) fn spawn_avatar_and_fairy(
    event_loop: &EventLoopWindowTarget<UserEvent>,
    proxy: EventLoopProxy<UserEvent>,
    port: u16,
    mon_x_phys: i32,
    mon_y_phys: i32,
    mon_w_phys: i32,
    mon_h_phys: i32,
    work_bottom_phys: i32,
    top_h_phys: i32,
    scale: f64,
) -> Result<(ManagedSurface, ManagedSurface, ManagedSurface, AvatarFairyState), String> {
    let dip = |v: f64| -> i32 { (v * scale).round() as i32 };

    // 4. Unified Alt+Space / Fairy Radial HUD (fullscreen transparent, click-through when closed)
    let radial = spawn_surface(
        event_loop,
        proxy.clone(),
        port,
        "radial",
        "Aither Quick Radial",
        "/quick-radial",
        mon_x_phys,
        mon_y_phys,
        mon_w_phys,
        mon_h_phys,
        true,
        true,
        false,
        false,
    )?;
    #[cfg(windows)]
    {
        use tao::platform::windows::WindowExtWindows;
        let h = radial.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_exact_bounds(h, mon_x_phys, mon_y_phys, mon_w_phys, mon_h_phys);
        win32_ops::appbar::set_click_through(h, true);
    }

    // 4b. Native WebView2 Real 3D VRM Avatar Host (bottom-right, frameless transparent, right-click -> Alt+Space Radial)
    // When `has_desk_vrm` is false, keep `avatar_host` hidden so only ONE clean companion (`fairy_orb`) sits at bottom-right.
    let has_desk_vrm = resolve_desk_dist_dir().is_some();
    let (av_w_phys, av_h_phys, av_path) = if has_desk_vrm {
        (
            dip(380.0),
            dip(620.0),
            format!(
                "/desk-vrm/index.html?model=http://127.0.0.1:{}/desk-vrm/assets/model-avreg-aither-v2.vrm",
                port
            ),
        )
    } else {
        (dip(128.0), dip(128.0), "/avatar".to_string())
    };
    let av_x_phys = (mon_x_phys + mon_w_phys - av_w_phys - dip(18.0)).max(mon_x_phys + dip(8.0));
    let av_y_phys = (work_bottom_phys - av_h_phys - dip(10.0)).max(mon_y_phys + top_h_phys + dip(8.0));
    let avatar_host = spawn_surface(
        event_loop,
        proxy.clone(),
        port,
        "avatar",
        "Aither Companion",
        &av_path,
        av_x_phys,
        av_y_phys,
        av_w_phys,
        av_h_phys,
        true,
        true,
        has_desk_vrm,
        false,
    )?;
    #[cfg(windows)]
    {
        use tao::platform::windows::WindowExtWindows;
        let h = avatar_host.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_exact_bounds(h, av_x_phys, av_y_phys, av_w_phys, av_h_phys);
        // Start click-through until live silhouette boxes arrive from the WebView renderer
        win32_ops::appbar::set_click_through(h, true);
    }

    // 4c. Floating White-Gold Winged Fairy Orb (clean single companion when !has_desk_vrm, or beside Aither VRM)
    let fairy_size_phys = dip(92.0);
    let fairy_x_phys = if has_desk_vrm {
        (av_x_phys - dip(74.0)).max(mon_x_phys + dip(16.0))
    } else {
        (mon_x_phys + mon_w_phys - fairy_size_phys - dip(18.0)).max(mon_x_phys + dip(16.0))
    };
    let fairy_y_phys = if has_desk_vrm {
        (av_y_phys + dip(36.0)).max(mon_y_phys + top_h_phys + dip(12.0))
    } else {
        (work_bottom_phys - fairy_size_phys - dip(12.0)).max(mon_y_phys + top_h_phys + dip(12.0))
    };
    let fairy_orb = spawn_surface(
        event_loop,
        proxy,
        port,
        "fairy",
        "Aither Fairy",
        "/fairy",
        fairy_x_phys,
        fairy_y_phys,
        fairy_size_phys,
        fairy_size_phys,
        true,
        true,
        true,
        false,
    )?;
    #[cfg(windows)]
    {
        use tao::platform::windows::WindowExtWindows;
        let h = fairy_orb.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_exact_bounds(
            h,
            fairy_x_phys,
            fairy_y_phys,
            fairy_size_phys,
            fairy_size_phys,
        );
    }

    let state = AvatarFairyState {
        radial_open: false,
        avatar_visible: has_desk_vrm,
        fairy_visible: true,
        avatar_docked: false,
        #[cfg(windows)]
        avatar_click_through: true,
        avatar_boxes: Vec::new(),
        avatar_js_interactive: None,
        last_cursor_local: None,
        av_x_phys,
        av_y_phys,
        radial_bounds: (mon_x_phys, mon_y_phys, mon_w_phys, mon_h_phys),
        work_bounds: (
            mon_x_phys,
            mon_y_phys + top_h_phys,
            mon_x_phys + mon_w_phys,
            work_bottom_phys,
        ),
    };

    Ok((radial, avatar_host, fairy_orb, state))
}

#[allow(dead_code, clippy::too_many_arguments)]
pub(crate) fn reflow_avatar_and_fairy(
    surfaces: &HashMap<String, ManagedSurface>,
    st: &mut AvatarFairyState,
    mon_x_phys: i32,
    mon_y_phys: i32,
    mon_w_phys: i32,
    mon_h_phys: i32,
    work_bottom_phys: i32,
    top_h_phys: i32,
    scale: f64,
) {
    let dip = |v: f64| -> i32 { (v * scale).round() as i32 };
    let base_zoom = crate::ui_gui::base_webview_zoom();
    st.radial_bounds = (mon_x_phys, mon_y_phys, mon_w_phys, mon_h_phys);
    st.work_bounds = (
        mon_x_phys,
        mon_y_phys + top_h_phys,
        mon_x_phys + mon_w_phys,
        work_bottom_phys,
    );
    if let Some(r) = surfaces.get("radial") {
        r.window
            .set_outer_position(PhysicalPosition::new(mon_x_phys, mon_y_phys));
        r.window.set_inner_size(PhysicalSize::new(
            mon_w_phys.max(1) as u32,
            mon_h_phys.max(1) as u32,
        ));
        let _ = r.webview.zoom(base_zoom);
    }
    let has_desk_vrm = resolve_desk_dist_dir().is_some();
    let (av_w_phys, av_h_phys) = if has_desk_vrm {
        (dip(360.0), dip(580.0))
    } else {
        (dip(128.0), dip(128.0))
    };
    st.av_x_phys = (mon_x_phys + mon_w_phys - av_w_phys - dip(18.0)).max(mon_x_phys + dip(8.0));
    st.av_y_phys = (work_bottom_phys - av_h_phys - dip(10.0)).max(mon_y_phys + top_h_phys + dip(8.0));
    st.avatar_boxes.clear();
    st.avatar_js_interactive = None;
    if let Some(av) = surfaces.get("avatar") {
        let target_x = if st.avatar_docked {
            mon_x_phys + dip(14.0)
        } else {
            st.av_x_phys
        };
        av.window
            .set_outer_position(PhysicalPosition::new(target_x, st.av_y_phys));
        av.window.set_inner_size(PhysicalSize::new(
            av_w_phys.max(1) as u32,
            av_h_phys.max(1) as u32,
        ));
        if !has_desk_vrm {
            st.avatar_visible = false;
            av.set_visible(false);
        }
        let _ = av.webview.zoom(base_zoom);
    }
    let fairy_size_phys = dip(92.0);
    let fairy_x_phys = if has_desk_vrm {
        (st.av_x_phys - dip(74.0)).max(mon_x_phys + dip(16.0))
    } else {
        (mon_x_phys + mon_w_phys - fairy_size_phys - dip(18.0)).max(mon_x_phys + dip(16.0))
    };
    let fairy_y_phys = if has_desk_vrm {
        (st.av_y_phys + dip(36.0)).max(mon_y_phys + top_h_phys + dip(12.0))
    } else {
        (work_bottom_phys - fairy_size_phys - dip(12.0)).max(mon_y_phys + top_h_phys + dip(12.0))
    };
    if let Some(fy) = surfaces.get("fairy") {
        fy.window
            .set_outer_position(PhysicalPosition::new(fairy_x_phys, fairy_y_phys));
        fy.window.set_inner_size(PhysicalSize::new(
            fairy_size_phys.max(1) as u32,
            fairy_size_phys.max(1) as u32,
        ));
        let _ = fy.webview.zoom(base_zoom);
    }
}

/// Repositions the 3D Avatar & Fairy cleanly inside the current inner workspace box
/// (`inner_left..inner_right`, `inner_top..inner_bottom`) so Aither stands above the
/// Bottom Hotbar and clear of the Right awcopilot Rail.
#[allow(clippy::too_many_arguments)]
pub(crate) fn align_avatar_to_box(
    surfaces: &HashMap<String, ManagedSurface>,
    st: &mut AvatarFairyState,
    inner_left: i32,
    inner_top: i32,
    inner_right: i32,
    inner_bottom: i32,
    scale: f64,
) {
    let dip = |v: f64| -> i32 { (v * scale).round() as i32 };
    let base_zoom = crate::ui_gui::base_webview_zoom();
    st.work_bounds = (inner_left, inner_top, inner_right, inner_bottom);
    let has_desk_vrm = resolve_desk_dist_dir().is_some();
    let (av_w_phys, av_h_phys) = if has_desk_vrm {
        (dip(360.0), dip(580.0))
    } else {
        (dip(128.0), dip(128.0))
    };
    let box_h = (inner_bottom - inner_top).max(dip(240.0));
    let clamped_h = av_h_phys.min((box_h - dip(12.0)).max(dip(200.0)));
    let clamped_w = if has_desk_vrm && clamped_h < av_h_phys {
        ((clamped_h as f64) * (360.0 / 580.0)).round() as i32
    } else {
        av_w_phys
    };
    st.av_x_phys = (inner_right - clamped_w - dip(14.0)).max(inner_left + dip(8.0));
    st.av_y_phys = (inner_bottom - clamped_h - dip(4.0)).max(inner_top + dip(4.0));
    if !has_desk_vrm {
        st.avatar_visible = false;
    }
    if let Some(av) = surfaces.get("avatar") {
        let should_show = has_desk_vrm && st.avatar_visible && !st.avatar_docked;
        av.window
            .set_outer_position(PhysicalPosition::new(st.av_x_phys, st.av_y_phys));
        av.window.set_inner_size(PhysicalSize::new(
            clamped_w.max(1) as u32,
            clamped_h.max(1) as u32,
        ));
        #[cfg(windows)]
        {
            use tao::platform::windows::WindowExtWindows;
            win32_ops::appbar::set_exact_bounds(
                av.window.hwnd(),
                st.av_x_phys,
                st.av_y_phys,
                clamped_w,
                clamped_h,
            );
            if !should_show {
                st.avatar_click_through = true;
                win32_ops::appbar::set_click_through(av.window.hwnd(), true);
            }
        }
        av.set_visible(should_show);
        let _ = av.webview.zoom(base_zoom);
    }
    let fairy_size_phys = dip(92.0);
    let fairy_x_phys = if has_desk_vrm {
        (st.av_x_phys - dip(74.0)).max(inner_left + dip(12.0))
    } else {
        (inner_right - fairy_size_phys - dip(14.0)).max(inner_left + dip(12.0))
    };
    let fairy_y_phys = if has_desk_vrm {
        (st.av_y_phys + dip(36.0)).clamp(
            inner_top + dip(8.0),
            (inner_bottom - fairy_size_phys - dip(8.0)).max(inner_top + dip(8.0)),
        )
    } else {
        (inner_bottom - fairy_size_phys - dip(8.0)).clamp(
            inner_top + dip(8.0),
            (inner_bottom - fairy_size_phys - dip(8.0)).max(inner_top + dip(8.0)),
        )
    };
    if let Some(fy) = surfaces.get("fairy") {
        let should_show = st.fairy_visible && !st.avatar_docked;
        fy.window
            .set_outer_position(PhysicalPosition::new(fairy_x_phys, fairy_y_phys));
        #[cfg(windows)]
        {
            use tao::platform::windows::WindowExtWindows;
            win32_ops::appbar::set_exact_bounds(
                fy.window.hwnd(),
                fairy_x_phys,
                fairy_y_phys,
                fairy_size_phys,
                fairy_size_phys,
            );
        }
        fy.set_visible(should_show);
        let _ = fy.webview.zoom(base_zoom);
    }
}

pub(crate) fn set_radial_open(
    surfaces: &HashMap<String, ManagedSurface>,
    st: &mut AvatarFairyState,
    open: bool,
    page: usize,
) {
    st.radial_open = open;
    if let Some(r) = surfaces.get("radial") {
        #[cfg(windows)]
        {
            use tao::platform::windows::WindowExtWindows;
            win32_ops::appbar::set_click_through(r.window.hwnd(), !open);
        }
        r.window.set_visible(open);
        if open {
            #[cfg(windows)]
            {
                use tao::platform::windows::WindowExtWindows;
                win32_ops::appbar::set_exact_bounds(
                    r.window.hwnd(),
                    st.radial_bounds.0,
                    st.radial_bounds.1,
                    st.radial_bounds.2,
                    st.radial_bounds.3,
                );
            }
            let _ = r.webview.zoom(crate::ui_gui::base_webview_zoom());
            r.window.set_focus();
        }
        r.dispatch_js(
            "radial:state",
            &json!({ "open": open, "visible": open, "page": page }),
        );
        let _ = r.webview.evaluate_script(&format!(
            "window.__setRadialPage && window.__setRadialPage({page});"
        ));
    }
}

pub(crate) fn set_display_mode(
    surfaces: &HashMap<String, ManagedSurface>,
    state_arc: &Arc<Mutex<ShellState>>,
    st: &mut AvatarFairyState,
    mode: &str,
    waiting: usize,
) -> Option<Value> {
    let normalized = match mode.trim().to_ascii_lowercase().as_str() {
        "avatar" => "avatar",
        "fairy" => "fairy",
        "swarm" => "swarm",
        _ => "both",
    };
    let state_json = if let Ok(mut s) = state_arc.lock() {
        s.avatar_mode = normalized.to_string();
        save_persisted_state(&s);
        Some(s.to_electron_json())
    } else {
        None
    };
    let has_desk_vrm = resolve_desk_dist_dir().is_some();
    let (show_av, show_fy) = resolve_companion_visibility(normalized, has_desk_vrm, st.avatar_docked);
    st.avatar_visible = has_desk_vrm
        && (normalized == "avatar" || normalized == "both" || normalized == "swarm");
    st.fairy_visible = !has_desk_vrm
        || normalized == "fairy"
        || normalized == "both"
        || normalized == "swarm";
    if let Some(av) = surfaces.get("avatar") {
        av.set_visible(show_av);
        #[cfg(windows)]
        if !show_av {
            use tao::platform::windows::WindowExtWindows;
            st.avatar_click_through = true;
            win32_ops::appbar::set_click_through(av.window.hwnd(), true);
        }
        av.dispatch_js("avatar:badge", &json!({ "waiting": waiting, "mode": normalized }));
        av.dispatch_js("avatar:mode", &json!({ "mode": normalized }));
    }
    if let Some(fy) = surfaces.get("fairy") {
        fy.set_visible(show_fy);
        fy.dispatch_js("avatar:badge", &json!({ "waiting": waiting, "mode": normalized }));
        fy.dispatch_js("avatar:mode", &json!({ "mode": normalized }));
    }
    state_json
}

pub(crate) fn toggle_avatar_fairy(
    surfaces: &HashMap<String, ManagedSurface>,
    st: &mut AvatarFairyState,
) -> bool {
    let has_desk_vrm = resolve_desk_dist_dir().is_some();
    let currently_shown = !st.avatar_docked && (st.avatar_visible || st.fairy_visible);
    let next = !currently_shown;
    if next {
        st.avatar_docked = false;
    }
    let show_av = next && has_desk_vrm;
    st.avatar_visible = show_av;
    st.fairy_visible = next;
    if let Some(av) = surfaces.get("avatar") {
        av.set_visible(show_av);
        #[cfg(windows)]
        if !show_av {
            use tao::platform::windows::WindowExtWindows;
            st.avatar_click_through = true;
            win32_ops::appbar::set_click_through(av.window.hwnd(), true);
        }
    }
    if let Some(fy) = surfaces.get("fairy") {
        fy.set_visible(next);
    }
    next
}

/// Docks or detaches BOTH the floating 3D Avatar and Winged Fairy into/out of the Left Rail.
/// When `docked == true`, both floating desktop windows hide cleanly so only the Left Rail
/// companion card is shown; when `docked == false`, both reappear inside the inner workspace box.
pub(crate) fn apply_avatar_dock_state(
    surfaces: &HashMap<String, ManagedSurface>,
    state_arc: &Arc<Mutex<ShellState>>,
    st: &mut AvatarFairyState,
    docked: bool,
    _scale: f64,
    _mon_x_phys: i32,
) {
    let has_desk_vrm = resolve_desk_dist_dir().is_some();
    st.avatar_docked = docked;
    if !docked {
        st.avatar_visible = has_desk_vrm;
        st.fairy_visible = true;
    }
    let state_json = if let Ok(mut s) = state_arc.lock() {
        s.avatar_docked = docked;
        save_persisted_state(&s);
        Some(s.to_electron_json())
    } else {
        None
    };
    if let Some(av) = surfaces.get("avatar") {
        let show_av = has_desk_vrm && !docked && st.avatar_visible;
        if show_av {
            av.window
                .set_outer_position(PhysicalPosition::new(st.av_x_phys, st.av_y_phys));
            let _ = av.webview.zoom(crate::ui_gui::base_webview_zoom());
        } else {
            #[cfg(windows)]
            {
                use tao::platform::windows::WindowExtWindows;
                st.avatar_click_through = true;
                win32_ops::appbar::set_click_through(av.window.hwnd(), true);
            }
        }
        av.set_visible(show_av);
        av.dispatch_js("avatar:dock", &json!({ "docked": docked }));
    }
    if let Some(fy) = surfaces.get("fairy") {
        let show_fy = !docked && st.fairy_visible;
        fy.set_visible(show_fy);
        if show_fy {
            let _ = fy.webview.zoom(crate::ui_gui::base_webview_zoom());
        }
        fy.dispatch_js("avatar:dock", &json!({ "docked": docked }));
    }
    if let Some(left) = surfaces.get("left") {
        left.dispatch_js("avatar:dock", &json!({ "docked": docked }));
    }
    if let Some(ref v) = state_json {
        for s in surfaces.values() {
            s.dispatch_js("shell-state", v);
        }
    }
}

#[cfg(windows)]
pub(crate) fn tick_hit_test(
    surfaces: &HashMap<String, ManagedSurface>,
    st: &mut AvatarFairyState,
    cx: i32,
    cy: i32,
) {
    use tao::platform::windows::WindowExtWindows;
    if !st.avatar_visible {
        return;
    }
    if let Some(av) = surfaces.get("avatar") {
        if let Ok(pos) = av.window.outer_position() {
            let sz = av.window.outer_size();
            let sf = av.window.scale_factor().max(1.0);
            let lx = (cx - pos.x) as f64 / sf;
            let ly = (cy - pos.y) as f64 / sf;
            let lw = (sz.width as f64) / sf;
            let lh = (sz.height as f64) / sf;
            if lx >= 0.0 && ly >= 0.0 && lx <= lw && ly <= lh {
                st.last_cursor_local = Some((lx, ly));
            } else {
                st.last_cursor_local = None;
            }
            if let Some((jx, jy, interactive)) = st.avatar_js_interactive {
                let clear_r = if interactive { 8.0 } else { 4.0 };
                if (lx - jx).hypot(ly - jy) > clear_r {
                    st.avatar_js_interactive = None;
                }
            }
            let over_body = compute_avatar_hit(
                lx,
                ly,
                lw,
                lh,
                &st.avatar_boxes,
                st.avatar_js_interactive,
            );
            let want_ct = !over_body;
            if want_ct != st.avatar_click_through {
                st.avatar_click_through = want_ct;
                win32_ops::appbar::set_click_through(av.window.hwnd(), want_ct);
            }
        }
    }
}

pub(crate) fn handle_avatar_fairy_ipc(
    typ: &str,
    v: &Value,
    surfaces: &HashMap<String, ManagedSurface>,
    state_arc: &Arc<Mutex<ShellState>>,
    st: &mut AvatarFairyState,
    scale: f64,
    mon_x_phys: i32,
) -> bool {
    match typ {
        "avatar:dock" => {
            let docked = v.get("docked").and_then(|x| x.as_bool()).unwrap_or(false);
            apply_avatar_dock_state(surfaces, state_arc, st, docked, scale, mon_x_phys);
            true
        }
        "avatar:drag-start" => {
            if let Some(av) = surfaces.get("avatar") {
                #[cfg(windows)]
                {
                    use tao::platform::windows::WindowExtWindows;
                    st.avatar_click_through = false;
                    win32_ops::appbar::set_click_through(av.window.hwnd(), false);
                }
                let _ = av.window.drag_window();
            }
            true
        }
        "fairy:drag-start" => {
            if let Some(fy) = surfaces.get("fairy") {
                let _ = fy.window.drag_window();
            }
            true
        }
        "avatar:boxes" => {
            let explicit_clear = v.get("clear").and_then(|x| x.as_bool()).unwrap_or(false);
            if let Some(arr) = v.get("boxes").and_then(|x| x.as_array()) {
                let parsed: Vec<(f64, f64, f64, f64)> = arr
                    .iter()
                    .filter_map(|b| {
                        let x = b.get("x")?.as_f64()?;
                        let y = b.get("y")?.as_f64()?;
                        let w = b.get("w")?.as_f64()?;
                        let h = b.get("h")?.as_f64()?;
                        if w > 2.0 && h > 2.0 {
                            Some((x, y, w, h))
                        } else {
                            None
                        }
                    })
                    .collect();
                if !parsed.is_empty() || explicit_clear {
                    st.avatar_boxes = parsed;
                    st.avatar_js_interactive = None;
                }
                #[cfg(windows)]
                if st.avatar_visible {
                    if let Some((cx, cy)) = win32_ops::appbar::get_cursor_pos() {
                        tick_hit_test(surfaces, st, cx, cy);
                    }
                }
            }
            true
        }
        "avatar:zoom" => {
            if let Some(av) = surfaces.get("avatar") {
                let delta = parse_zoom_delta(v);
                let step = if delta > 0.0 {
                    1.08
                } else if delta < 0.0 {
                    0.92
                } else {
                    1.0
                };
                let cur = av.window.outer_size();
                let sf = av.window.scale_factor().max(1.0);
                let (wb_l, wb_t, wb_r, wb_b) = st.work_bounds;
                let max_h_dip = (((wb_b - wb_t).max(360) as f64) / sf * 0.76).clamp(380.0, 780.0);
                let max_w_dip = (max_h_dip * (380.0 / 620.0)).min(480.0);
                let cur_w_dip = (cur.width as f64) / sf;
                let next_w_dip = (cur_w_dip * step).clamp(340.0, max_w_dip);
                let next_h_dip = next_w_dip * (620.0 / 380.0);
                let next_w_phys = (next_w_dip * sf).round() as i32;
                let next_h_phys = (next_h_dip * sf).round() as i32;
                let ratio = if cur_w_dip > 1.0 { next_w_dip / cur_w_dip } else { 1.0 };
                for b in &mut st.avatar_boxes {
                    b.0 *= ratio;
                    b.1 *= ratio;
                    b.2 *= ratio;
                    b.3 *= ratio;
                }
                st.avatar_js_interactive = None;
                let cur_pos = av
                    .window
                    .outer_position()
                    .unwrap_or(PhysicalPosition::new(st.av_x_phys, st.av_y_phys));
                let clamped_x = cur_pos.x.clamp(wb_l, (wb_r - next_w_phys).max(wb_l));
                let clamped_y = cur_pos.y.clamp(wb_t, (wb_b - next_h_phys).max(wb_t));
                av.window
                    .set_outer_position(PhysicalPosition::new(clamped_x, clamped_y));
                av.window.set_inner_size(PhysicalSize::new(
                    next_w_phys.max(1) as u32,
                    next_h_phys.max(1) as u32,
                ));
                let _ = av.webview.zoom(crate::ui_gui::base_webview_zoom());
                #[cfg(windows)]
                if st.avatar_visible {
                    if let Some((cx, cy)) = win32_ops::appbar::get_cursor_pos() {
                        tick_hit_test(surfaces, st, cx, cy);
                    }
                }
            }
            true
        }
        "avatar:interactive" => {
            let interactive = v.get("interactive").and_then(|x| x.as_bool()).unwrap_or(false);
            if interactive {
                if let Some((lx, ly)) = st.last_cursor_local {
                    st.avatar_js_interactive = Some((lx, ly, true));
                }
                #[cfg(windows)]
                if let Some(av) = surfaces.get("avatar") {
                    use tao::platform::windows::WindowExtWindows;
                    if st.avatar_click_through {
                        st.avatar_click_through = false;
                        win32_ops::appbar::set_click_through(av.window.hwnd(), false);
                    }
                }
            } else {
                // Adjudicate JS setInteractive(false) against live silhouette boxes so
                // clickThrough.ts's 320ms timer never re-enables WS_EX_TRANSPARENT while
                // the cursor is inside st.avatar_boxes.
                #[cfg(windows)]
                if st.avatar_visible {
                    if let Some((cx, cy)) = win32_ops::appbar::get_cursor_pos() {
                        tick_hit_test(surfaces, st, cx, cy);
                    }
                }
            }
            true
        }
        "avatar:voice-listen-state" => true,
        "radial:open" => {
            let page = v.get("page").and_then(|x| x.as_u64()).unwrap_or(0) as usize;
            set_radial_open(surfaces, st, true, page);
            true
        }
        "radial:close" => {
            set_radial_open(surfaces, st, false, 0);
            true
        }
        "shell:run" | "radial:run" | "command-center:run" => {
            let cmd = v.get("cmd").and_then(|x| x.as_str()).unwrap_or("");
            match cmd {
                "avatar.drawer.toggle" => {
                    if typ == "radial:run" {
                        set_radial_open(surfaces, st, false, 0);
                    }
                    let next = !st.avatar_docked;
                    apply_avatar_dock_state(surfaces, state_arc, st, next, scale, mon_x_phys);
                    true
                }
                "avatar.drawer.detach" => {
                    if typ == "radial:run" {
                        set_radial_open(surfaces, st, false, 0);
                    }
                    apply_avatar_dock_state(surfaces, state_arc, st, false, scale, mon_x_phys);
                    true
                }
                "avatar.drawer.attach" => {
                    if typ == "radial:run" {
                        set_radial_open(surfaces, st, false, 0);
                    }
                    apply_avatar_dock_state(surfaces, state_arc, st, true, scale, mon_x_phys);
                    true
                }
                _ => false,
            }
        }
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn avatar_hit_test_is_strictly_click_through_when_boxes_empty_or_outside_silhouette() {
        // Empty boxes must NEVER fall back to a giant static rectangle
        assert!(!compute_avatar_hit(170.0, 270.0, 340.0, 540.0, &[], None));
        assert!(!compute_avatar_hit(10.0, 10.0, 340.0, 540.0, &[], None));

        // Warm-up js_interactive == true within 8 DIPs allows immediate interaction before boxes arrive
        assert!(compute_avatar_hit(
            170.0,
            270.0,
            360.0,
            590.0,
            &[],
            Some((172.0, 272.0, true))
        ));
        // Empty transparent corner stays click-through even during warm-up
        assert!(!compute_avatar_hit(
            10.0,
            10.0,
            360.0,
            590.0,
            &[],
            Some((172.0, 272.0, true))
        ));

        // Tight silhouette boxes around head + torso
        let boxes = vec![(130.0, 40.0, 80.0, 90.0), (110.0, 140.0, 120.0, 180.0)];

        // Empty transparent background corners must be click-through
        assert!(!compute_avatar_hit(20.0, 20.0, 340.0, 540.0, &boxes, None));
        assert!(!compute_avatar_hit(310.0, 480.0, 340.0, 540.0, &boxes, None));

        // Inside silhouette hits
        assert!(compute_avatar_hit(170.0, 85.0, 340.0, 540.0, &boxes, None));
        assert!(compute_avatar_hit(165.0, 200.0, 340.0, 540.0, &boxes, None));

        // Per-pixel WebGL alpha override (transparent gap inside silhouette band)
        assert!(!compute_avatar_hit(
            132.0,
            145.0,
            340.0,
            540.0,
            &boxes,
            Some((132.0, 145.0, false))
        ));
        // Moving > 4 DIPs away clears the local transparent-pixel cache
        assert!(compute_avatar_hit(
            140.0,
            145.0,
            340.0,
            540.0,
            &boxes,
            Some((132.0, 145.0, false))
        ));

        // Zoom delta parses both { delta } and Web { deltaY } (negative deltaY = zoom in > 0)
        assert_eq!(parse_zoom_delta(&json!({ "delta": 120.0 })), 120.0);
        assert_eq!(parse_zoom_delta(&json!({ "deltaY": -120.0, "pinch": false })), 120.0);
        assert_eq!(parse_zoom_delta(&json!({ "deltaY": 120.0 })), -120.0);
    }

    #[test]
    fn single_companion_visibility_suppresses_avatar_orb_without_vrm_dist() {
        for mode in ["both", "avatar", "fairy", "swarm"] {
            assert_eq!(
                resolve_companion_visibility(mode, false, false),
                (false, true),
                "mode={mode} without VRM dist must show ONLY fairy_orb"
            );
            assert_eq!(
                resolve_companion_visibility(mode, false, true),
                (false, false),
                "mode={mode} when docked must hide floating companions"
            );
        }
        assert_eq!(resolve_companion_visibility("both", true, false), (true, true));
        assert_eq!(resolve_companion_visibility("avatar", true, false), (true, false));
        assert_eq!(resolve_companion_visibility("fairy", true, false), (false, true));
    }

    #[test]
    fn avatar_fairy_source_preserves_aither_spelling_and_no_apple_cliches() {
        let src = include_str!("ui_avatar_fairy.rs");
        let prod = src.split("#[cfg(test)]").next().unwrap_or(src);
        assert!(!prod.is_empty());
        assert!(!prod.contains("-apple-system"));
        assert!(!prod.contains("SF Pro"));
        // Check user-facing title strings never spell "Aether"
        for line in prod.lines() {
            if line.contains("with_title(") || line.contains("\"Aether") {
                assert!(
                    !line.contains("\"Aether"),
                    "forbidden Aether spelling in ui_avatar_fairy.rs: {line}"
                );
            }
        }
    }
}
