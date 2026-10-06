use base64::Engine;
use rustls_pki_types::ServerName;
use sha1::{Digest, Sha1};
use std::io::{Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::sync::Arc;
use std::time::Duration;

#[derive(Debug, thiserror::Error)]
pub enum WsError {
    #[error("I/O error: {0}")]
    Io(#[from] std::io::Error),
    #[error("URL error: {0}")]
    Url(String),
    #[error("TLS error: {0}")]
    Tls(String),
    #[error("Handshake error: {0}")]
    Handshake(String),
    #[error("Protocol error: {0}")]
    Protocol(String),
    #[error("Deflate error: {0}")]
    Deflate(#[from] ws_pmd::CodecError),
    #[error("UTF-8 error: {0}")]
    Utf8(#[from] std::string::FromUtf8Error),
    #[error("Connection closed by peer")]
    ConnectionClosed,
}

pub enum Stream {
    Plain(TcpStream),
    Tls(Box<rustls::StreamOwned<rustls::ClientConnection, TcpStream>>),
}

impl Read for Stream {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        match self {
            Stream::Plain(s) => s.read(buf),
            Stream::Tls(s) => s.read(buf),
        }
    }
}

impl Write for Stream {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        match self {
            Stream::Plain(s) => s.write(buf),
            Stream::Tls(s) => s.write(buf),
        }
    }

    fn flush(&mut self) -> std::io::Result<()> {
        match self {
            Stream::Plain(s) => s.flush(),
            Stream::Tls(s) => s.flush(),
        }
    }
}

impl Stream {
    pub fn set_nodelay(&self, nodelay: bool) -> std::io::Result<()> {
        match self {
            Stream::Plain(s) => s.set_nodelay(nodelay),
            Stream::Tls(s) => s.get_ref().set_nodelay(nodelay),
        }
    }

    pub fn set_read_timeout(&self, dur: Option<Duration>) -> std::io::Result<()> {
        match self {
            Stream::Plain(s) => s.set_read_timeout(dur),
            Stream::Tls(s) => s.get_ref().set_read_timeout(dur),
        }
    }

    pub fn set_write_timeout(&self, dur: Option<Duration>) -> std::io::Result<()> {
        match self {
            Stream::Plain(s) => s.set_write_timeout(dur),
            Stream::Tls(s) => s.get_ref().set_write_timeout(dur),
        }
    }
}

#[derive(Debug, Clone, Copy, Default)]
pub struct FrameMetrics {
    pub compressed: bool,
    pub compressed_wire_bytes: usize,
    pub uncompressed_bytes: usize,
}

pub enum WsMessage {
    Text(String, FrameMetrics),
    Binary(Vec<u8>, FrameMetrics),
    Ping(Vec<u8>),
    Pong(Vec<u8>),
    Close(Option<u16>),
}

pub struct WebSocket {
    stream: Stream,
    decoder: Option<ws_pmd::Decoder>,
    fragment_opcode: Option<u8>,
    fragment_compressed: bool,
    fragment_payload: Vec<u8>,
    fragment_wire_compressed_bytes: usize,
    in_buf: Vec<u8>,
    in_pos: usize,
}

impl WebSocket {
    pub fn connect(
        url_str: &str,
        extra_headers: &[(&str, &str)],
        tls_config: Option<Arc<rustls::ClientConfig>>,
        offer_pmd: bool,
    ) -> Result<Self, WsError> {
        let url = url::Url::parse(url_str).map_err(|e| WsError::Url(e.to_string()))?;
        let is_tls = match url.scheme() {
            "ws" => false,
            "wss" => true,
            other => return Err(WsError::Url(format!("unsupported scheme: {}", other))),
        };
        let host = url.host_str().ok_or_else(|| WsError::Url("missing host".into()))?;
        let port = url.port().unwrap_or(if is_tls { 443 } else { 80 });
        let path = if url.path().is_empty() { "/" } else { url.path() };
        let path_and_query = match url.query() {
            Some(q) => format!("{}?{}", path, q),
            None => path.to_string(),
        };

        let host_cleaned = if host.starts_with('[') && host.ends_with(']') {
            &host[1..host.len() - 1]
        } else {
            host
        };

        let addrs = (host_cleaned, port)
            .to_socket_addrs()
            .map_err(WsError::Io)?;
        let mut tcp_stream = None;
        for addr in addrs {
            if let Ok(s) = TcpStream::connect_timeout(&addr, Duration::from_secs(5)) {
                tcp_stream = Some(s);
                break;
            }
        }
        let tcp_stream = tcp_stream.ok_or_else(|| WsError::Url(format!("unable to connect to {}", url_str)))?;
        let _ = tcp_stream.set_nodelay(true);

        let stream = if is_tls {
            let tls_cfg = tls_config.ok_or_else(|| WsError::Tls("TLS config required for wss://".into()))?;
            let server_name = ServerName::try_from(host_cleaned.to_string())
                .map_err(|e| WsError::Tls(format!("invalid server name {}: {}", host_cleaned, e)))?;
            let conn = rustls::ClientConnection::new(tls_cfg, server_name)
                .map_err(|e| WsError::Tls(e.to_string()))?;
            let tls_stream = rustls::StreamOwned::new(conn, tcp_stream);
            Stream::Tls(Box::new(tls_stream))
        } else {
            Stream::Plain(tcp_stream)
        };

        let host_hdr = if (is_tls && port == 443) || (!is_tls && port == 80) {
            host.to_string()
        } else {
            format!("{}:{}", host, port)
        };

        let nonce: [u8; 16] = fastrand::u128(..).to_ne_bytes();
        let sec_key = base64::engine::general_purpose::STANDARD.encode(nonce);

        let mut req_headers = http::HeaderMap::new();
        let offer = if offer_pmd {
            Some(
                ws_pmd::ClientOffer::install(ws_pmd::ClientConfig::new(), &mut req_headers)
                    .map_err(|e| WsError::Handshake(format!("failed to install pmd offer: {}", e)))?,
            )
        } else {
            None
        };

        let mut req = format!(
            "GET {} HTTP/1.1\r\n\
             Host: {}\r\n\
             Upgrade: websocket\r\n\
             Connection: Upgrade\r\n\
             Sec-WebSocket-Key: {}\r\n\
             Sec-WebSocket-Version: 13\r\n",
            path_and_query, host_hdr, sec_key
        );

        for (k, v) in extra_headers {
            req.push_str(&format!("{}: {}\r\n", k, v));
        }
        if let Some(ref off) = offer {
            if let Ok(val) = off.value().to_str() {
                req.push_str(&format!("Sec-WebSocket-Extensions: {}\r\n", val));
            }
        }
        req.push_str("\r\n");

        let mut ws = WebSocket {
            stream,
            decoder: None,
            fragment_opcode: None,
            fragment_compressed: false,
            fragment_payload: Vec::new(),
            fragment_wire_compressed_bytes: 0,
            in_buf: Vec::new(),
            in_pos: 0,
        };

        ws.stream.write_all(req.as_bytes())?;
        ws.stream.flush()?;

        // Read handshake response
        let header_len = loop {
            let mut headers_buf = [httparse::EMPTY_HEADER; 64];
            let mut resp = httparse::Response::new(&mut headers_buf);
            let unparsed = &ws.in_buf[ws.in_pos..];
            match resp.parse(unparsed) {
                Ok(httparse::Status::Complete(len)) => {
                    if resp.code != Some(101) {
                        let status_code = resp.code.unwrap_or(0);
                        let reason = resp.reason.unwrap_or("");
                        let body_slice = &unparsed[len..];
                        let body = String::from_utf8_lossy(body_slice);
                        return Err(WsError::Handshake(format!(
                            "HTTP error: {} {} body: {}",
                            status_code, reason, body
                        )));
                    }

                    // Verify Sec-WebSocket-Accept
                    let mut hasher = Sha1::new();
                    hasher.update(sec_key.as_bytes());
                    hasher.update(b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11");
                    let expected_accept = base64::engine::general_purpose::STANDARD.encode(hasher.finalize());

                    let mut accept_ok = false;
                    let mut resp_headers = http::HeaderMap::new();
                    for h in resp.headers.iter() {
                        let h_name = h.name.to_ascii_lowercase();
                        if h_name == "sec-websocket-accept" {
                            if let Ok(val_str) = std::str::from_utf8(h.value) {
                                if val_str.trim() == expected_accept {
                                    accept_ok = true;
                                }
                            }
                        }
                        if let (Ok(name), Ok(val)) = (
                            http::header::HeaderName::from_bytes(h.name.as_bytes()),
                            http::header::HeaderValue::from_bytes(h.value),
                        ) {
                            resp_headers.append(name, val);
                        }
                    }

                    if !accept_ok {
                        return Err(WsError::Handshake("Sec-WebSocket-Accept mismatch or missing".into()));
                    }

                    // Deflate negotiation
                    if let Some(off) = offer {
                        let handshake = off
                            .seal(&req_headers)
                            .map_err(|e| WsError::Handshake(format!("failed to seal offer: {}", e)))?;
                        let negotiated = handshake
                            .finish(&resp_headers, ws_pmd::PmdComposition::Compatible)
                            .map_err(|e| WsError::Handshake(format!("pmd negotiation failed: {}", e)))?;
                        if let Some(agreed) = negotiated {
                            let (_encoder, decoder) = agreed.into_codecs(ws_pmd::EncoderConfig::new());
                            ws.decoder = Some(decoder);
                        }
                    }

                    break len;
                }
                Ok(httparse::Status::Partial) => {
                    let mut chunk = [0u8; 4096];
                    let n = ws.stream.read(&mut chunk)?;
                    if n == 0 {
                        return Err(WsError::Handshake("unexpected EOF during handshake".into()));
                    }
                    ws.in_buf.extend_from_slice(&chunk[..n]);
                }
                Err(e) => return Err(WsError::Handshake(format!("invalid HTTP response: {}", e))),
            }
        };

        ws.in_pos += header_len;
        Ok(ws)
    }

    pub fn set_nodelay(&self, nodelay: bool) -> std::io::Result<()> {
        self.stream.set_nodelay(nodelay)
    }

    pub fn set_read_timeout(&self, dur: Option<Duration>) -> std::io::Result<()> {
        self.stream.set_read_timeout(dur)
    }

    pub fn set_write_timeout(&self, dur: Option<Duration>) -> std::io::Result<()> {
        self.stream.set_write_timeout(dur)
    }

    fn fill_to(&mut self, required_len: usize) -> Result<(), WsError> {
        while self.in_buf.len() - self.in_pos < required_len {
            if self.in_pos > 0 {
                self.in_buf.drain(..self.in_pos);
                self.in_pos = 0;
            }
            let mut chunk = [0u8; 16384];
            match self.stream.read(&mut chunk) {
                Ok(0) => {
                    if self.in_buf.is_empty() {
                        return Err(WsError::ConnectionClosed);
                    } else {
                        return Err(WsError::Io(std::io::Error::new(
                            std::io::ErrorKind::UnexpectedEof,
                            "connection closed mid-frame",
                        )));
                    }
                }
                Ok(n) => {
                    self.in_buf.extend_from_slice(&chunk[..n]);
                }
                Err(e) => return Err(WsError::Io(e)),
            }
        }
        Ok(())
    }

    pub fn read_message(&mut self) -> Result<WsMessage, WsError> {
        loop {
            // Read 2-byte header
            self.fill_to(2)?;
            let b0 = self.in_buf[self.in_pos];
            let b1 = self.in_buf[self.in_pos + 1];

            let fin = (b0 & 0x80) != 0;
            let rsv1 = (b0 & 0x40) != 0;
            let rsv2 = (b0 & 0x20) != 0;
            let rsv3 = (b0 & 0x10) != 0;
            let opcode = b0 & 0x0F;

            let masked = (b1 & 0x80) != 0;
            let len_code = b1 & 0x7F;

            if rsv2 || rsv3 {
                return Err(WsError::Protocol("RSV2 and RSV3 must be 0".into()));
            }

            let mut hdr_size = 2;
            if len_code == 126 {
                hdr_size += 2;
            } else if len_code == 127 {
                hdr_size += 8;
            }
            if masked {
                hdr_size += 4;
            }

            self.fill_to(hdr_size)?;

            let mut offset = self.in_pos + 2;
            let payload_len: usize = match len_code {
                n @ 0..=125 => n as usize,
                126 => {
                    let v = u16::from_be_bytes([self.in_buf[offset], self.in_buf[offset + 1]]) as usize;
                    offset += 2;
                    v
                }
                127 => {
                    let v = u64::from_be_bytes(self.in_buf[offset..offset + 8].try_into().unwrap()) as usize;
                    offset += 8;
                    v
                }
                _ => unreachable!(),
            };

            let mask = if masked {
                let m: [u8; 4] = self.in_buf[offset..offset + 4].try_into().unwrap();
                Some(m)
            } else {
                None
            };

            let total_frame_size = hdr_size + payload_len;
            self.fill_to(total_frame_size)?;

            let payload_start = self.in_pos + hdr_size;
            let payload_end = payload_start + payload_len;
            let mut payload = self.in_buf[payload_start..payload_end].to_vec();
            if let Some(m) = mask {
                for (i, b) in payload.iter_mut().enumerate() {
                    *b ^= m[i % 4];
                }
            }
            self.in_pos = payload_end;

            // Control frames
            if opcode >= 0x8 {
                if !fin {
                    return Err(WsError::Protocol("Control frame must not be fragmented".into()));
                }
                if payload_len > 125 {
                    return Err(WsError::Protocol("Control frame payload too large".into()));
                }
                match opcode {
                    0x8 => {
                        let _ = self.write_control_frame(0x8, &[]);
                        let code = if payload.len() >= 2 {
                            Some(u16::from_be_bytes([payload[0], payload[1]]))
                        } else {
                            None
                        };
                        return Ok(WsMessage::Close(code));
                    }
                    0x9 => {
                        self.write_control_frame(0xA, &payload)?;
                        return Ok(WsMessage::Ping(payload));
                    }
                    0xA => {
                        return Ok(WsMessage::Pong(payload));
                    }
                    _ => return Err(WsError::Protocol(format!("unknown control opcode: {}", opcode))),
                }
            }

            // Data frames
            match opcode {
                0x1 | 0x2 => {
                    if self.fragment_opcode.is_some() {
                        return Err(WsError::Protocol(
                            "New data frame received before previous fragmented message completed".into(),
                        ));
                    }
                    self.fragment_opcode = Some(opcode);
                    self.fragment_compressed = rsv1;
                    self.fragment_wire_compressed_bytes = 0;
                }
                0x0 => {
                    if self.fragment_opcode.is_none() {
                        return Err(WsError::Protocol(
                            "Continuation frame received without an open message".into(),
                        ));
                    }
                    if rsv1 {
                        return Err(WsError::Protocol(
                            "RSV1 must not be set on continuation frame".into(),
                        ));
                    }
                }
                _ => return Err(WsError::Protocol(format!("unknown data opcode: {}", opcode))),
            }

            let is_compressed = self.fragment_compressed;
            let msg_opcode = self.fragment_opcode.unwrap();

            if is_compressed {
                let decoder = self
                    .decoder
                    .as_mut()
                    .ok_or_else(|| WsError::Protocol("RSV1 set but permessage-deflate not negotiated".into()))?;
                self.fragment_wire_compressed_bytes += payload_len;
                let decompressed = decoder.decompress(
                    &payload,
                    fin,
                    ws_pmd::DecompressedLimit::bytes(64 * 1024 * 1024),
                )?;
                self.fragment_payload.extend_from_slice(&decompressed);
            } else {
                self.fragment_payload.extend_from_slice(&payload);
            }

            if !fin {
                continue;
            }

            // Message complete
            self.fragment_opcode = None;
            let complete_payload = std::mem::take(&mut self.fragment_payload);
            let wire_compressed_bytes = self.fragment_wire_compressed_bytes;
            self.fragment_wire_compressed_bytes = 0;
            self.fragment_compressed = false;

            let metrics = FrameMetrics {
                compressed: is_compressed,
                compressed_wire_bytes: if is_compressed {
                    wire_compressed_bytes
                } else {
                    0
                },
                uncompressed_bytes: complete_payload.len(),
            };

            if msg_opcode == 0x1 {
                let text = String::from_utf8(complete_payload).map_err(WsError::Utf8)?;
                return Ok(WsMessage::Text(text, metrics));
            } else {
                return Ok(WsMessage::Binary(complete_payload, metrics));
            }
        }
    }

    fn write_control_frame(&mut self, opcode: u8, payload: &[u8]) -> Result<(), WsError> {
        self.write_frame(opcode, payload)
    }

    fn write_frame(&mut self, opcode: u8, payload: &[u8]) -> Result<(), WsError> {
        let mask: [u8; 4] = fastrand::u32(..).to_ne_bytes();
        let mut header = Vec::with_capacity(14 + payload.len());
        header.push(0x80 | opcode);
        let len = payload.len();
        if len <= 125 {
            header.push(0x80 | (len as u8));
        } else if len <= 65535 {
            header.push(0x80 | 126);
            header.extend_from_slice(&(len as u16).to_be_bytes());
        } else {
            header.push(0x80 | 127);
            header.extend_from_slice(&(len as u64).to_be_bytes());
        }
        header.extend_from_slice(&mask);
        for (i, &b) in payload.iter().enumerate() {
            header.push(b ^ mask[i % 4]);
        }
        self.stream.write_all(&header)?;
        self.stream.flush()?;
        Ok(())
    }

    pub fn write_text(&mut self, text: &str) -> Result<(), WsError> {
        self.write_frame(0x1, text.as_bytes())
    }

    pub fn write_pong(&mut self, payload: &[u8]) -> Result<(), WsError> {
        self.write_frame(0xA, payload)
    }

    pub fn close(&mut self, code: Option<u16>) -> Result<(), WsError> {
        let payload = code.map(|c| c.to_be_bytes().to_vec()).unwrap_or_default();
        let _ = self.write_frame(0x8, &payload);
        Ok(())
    }
}
