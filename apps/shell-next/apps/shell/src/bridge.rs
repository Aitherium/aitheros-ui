use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::time::{Duration, Instant};

use aitheros_shell_core::{HudMessage, HudMessageStatus, ServiceHealthProbe, offline_hud_reply};

const PROBE_TIMEOUT: Duration = Duration::from_millis(120);
const CHAT_TIMEOUT: Duration = Duration::from_millis(1500);

#[must_use]
pub fn probe_tcp_port(id: &str, name: &str, port: u16, url: &str) -> ServiceHealthProbe {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let start = Instant::now();
    match TcpStream::connect_timeout(&addr, PROBE_TIMEOUT) {
        Ok(stream) => {
            drop(stream);
            let ms = start.elapsed().as_millis() as u64;
            ServiceHealthProbe {
                id: id.to_owned(),
                name: name.to_owned(),
                port,
                url: url.to_owned(),
                status: "ok".to_owned(),
                latency_ms: Some(ms),
                detail: Some(format!("listening on 127.0.0.1:{port} ({ms}ms)")),
            }
        }
        Err(_) => {
            let human_name = match port {
                8182 => "the MCP gateway",
                8362 => "the adk daemon",
                47931 => "the desk bridge",
                8768 => "awvoice",
                10001 => "the awsh chat bridge",
                _ => name,
            };
            ServiceHealthProbe {
                id: id.to_owned(),
                name: name.to_owned(),
                port,
                url: url.to_owned(),
                status: "offline".to_owned(),
                latency_ms: None,
                detail: Some(format!("{human_name} is not answering (:{port})")),
            }
        }
    }
}

#[must_use]
pub fn probe_all_services() -> Vec<ServiceHealthProbe> {
    vec![
        probe_tcp_port(
            "mcp-gateway",
            "MCP Gateway",
            8182,
            "http://127.0.0.1:8182/health",
        ),
        probe_tcp_port(
            "adk-daemon",
            "ADK Daemon",
            8362,
            "http://127.0.0.1:8362/health",
        ),
        probe_tcp_port(
            "desk-bridge",
            "Desk Bridge",
            47931,
            "http://127.0.0.1:47931/health",
        ),
        probe_tcp_port(
            "awvoice",
            "AitherVoice",
            8768,
            "http://127.0.0.1:8768/health",
        ),
    ]
}

#[must_use]
pub fn is_awsh_chat_bridge_online() -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], 10001));
    TcpStream::connect_timeout(&addr, PROBE_TIMEOUT).is_ok()
}

const MAX_CHAT_RESPONSE_BYTES: usize = 4 * 1024 * 1024;

fn find_subslice(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    haystack.windows(needle.len()).position(|w| w == needle)
}

fn decode_chunked_body(mut data: &[u8]) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    loop {
        let line_end = find_subslice(data, b"\r\n")?;
        let size_line = std::str::from_utf8(&data[..line_end]).ok()?;
        let size_hex = size_line.split(';').next()?.trim();
        let size = usize::from_str_radix(size_hex, 16).ok()?;
        data = &data[line_end + 2..];
        if size == 0 {
            return Some(out);
        }
        if out.len().saturating_add(size) > MAX_CHAT_RESPONSE_BYTES {
            return None;
        }
        if data.len() < size + 2 {
            return None;
        }
        out.extend_from_slice(&data[..size]);
        if &data[size..size + 2] != b"\r\n" {
            return None;
        }
        data = &data[size + 2..];
    }
}

fn parse_http_json_body(raw: &[u8]) -> Option<String> {
    let header_end = find_subslice(raw, b"\r\n\r\n")?;
    let head = std::str::from_utf8(&raw[..header_end]).ok()?;
    let body = &raw[header_end + 4..];

    let mut is_chunked = false;
    for line in head.lines().skip(1) {
        if let Some((name, value)) = line.split_once(':') {
            if name.trim().eq_ignore_ascii_case("transfer-encoding")
                && value
                    .split(',')
                    .any(|token| token.trim().eq_ignore_ascii_case("chunked"))
            {
                is_chunked = true;
            }
        }
    }

    let decoded = if is_chunked {
        decode_chunked_body(body)?
    } else {
        body.to_vec()
    };
    String::from_utf8(decoded).ok()
}

pub fn post_awsh_chat(text: &str, session_id: Option<&str>) -> HudMessage {
    let addr = SocketAddr::from(([127, 0, 0, 1], 10001));
    post_awsh_chat_to(addr, 10001, text, session_id)
}

pub(crate) fn post_awsh_chat_to(
    addr: SocketAddr,
    display_port: u16,
    text: &str,
    session_id: Option<&str>,
) -> HudMessage {
    let Ok(mut stream) = TcpStream::connect_timeout(&addr, PROBE_TIMEOUT) else {
        return offline_hud_reply(display_port, false);
    };
    let _ = stream.set_read_timeout(Some(CHAT_TIMEOUT));
    let _ = stream.set_write_timeout(Some(CHAT_TIMEOUT));

    let body = serde_json::json!({
        "message": text,
        "session_id": session_id.unwrap_or("default"),
        "stream": false,
    })
    .to_string();

    let req = format!(
        "POST /chat HTTP/1.1\r\n\
         Host: 127.0.0.1:{display_port}\r\n\
         Content-Type: application/json\r\n\
         Content-Length: {}\r\n\
         Connection: close\r\n\r\n\
         {}",
        body.len(),
        body
    );

    if stream.write_all(req.as_bytes()).is_err() {
        return offline_hud_reply(display_port, true);
    }

    let mut raw = Vec::new();
    match stream.read_to_end(&mut raw) {
        Ok(0) | Err(_) => offline_hud_reply(display_port, true),
        Ok(_) => {
            let Some(payload) = parse_http_json_body(&raw) else {
                return offline_hud_reply(display_port, true);
            };
            let Ok(parsed) = serde_json::from_str::<serde_json::Value>(&payload) else {
                return offline_hud_reply(display_port, true);
            };
            let reply_text = parsed
                .get("reply")
                .or_else(|| parsed.get("text"))
                .or_else(|| parsed.get("content"))
                .and_then(|v| v.as_str())
                .map(str::trim)
                .filter(|s| !s.is_empty());
            let Some(reply_text) = reply_text else {
                return offline_hud_reply(display_port, true);
            };
            let model = parsed
                .get("model")
                .and_then(|v| v.as_str())
                .unwrap_or("aitherzeal-35b")
                .to_owned();
            let now = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map_or(0, |d| d.as_secs());
            HudMessage {
                id: format!("msg-bridge-{now}"),
                role: "assistant".to_owned(),
                author: "Aither".to_owned(),
                text: reply_text.to_owned(),
                timestamp: now,
                model,
                status: HudMessageStatus::Complete,
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;

    #[test]
    fn post_awsh_chat_decodes_chunked_http_json_without_false_timeout() {
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind mock chunked TCP server");
        let addr = listener.local_addr().expect("local_addr");
        let server = std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().expect("accept client");
            let mut req_buf = [0u8; 2048];
            let _ = stream.read(&mut req_buf);
            let part1 = br#"{"reply":"Chunked bridge ok","#;
            let part2 = br#""model":"aitherzeal-35b-dgx"}"#;
            let resp = format!(
                "HTTP/1.1 200 OK\r\n\
                 Content-Type: application/json\r\n\
                 Transfer-Encoding: chunked\r\n\
                 Connection: close\r\n\r\n\
                 {:x};ext=1\r\n{}\r\n\
                 {:x}\r\n{}\r\n\
                 0\r\n\r\n",
                part1.len(),
                std::str::from_utf8(part1).unwrap(),
                part2.len(),
                std::str::from_utf8(part2).unwrap(),
            );
            stream.write_all(resp.as_bytes()).expect("write chunked response");
        });

        let msg = post_awsh_chat_to(addr, addr.port(), "ping", Some("s1"));
        server.join().expect("server thread");

        assert_eq!(msg.status, HudMessageStatus::Complete);
        assert_eq!(msg.text, "Chunked bridge ok");
        assert_eq!(msg.model, "aitherzeal-35b-dgx");
        assert!(!msg.model.contains("fallback"));
    }
}
