// AutoDoc chat webview. Talks only to the extension via postMessage.
// All model output is HTML-escaped before formatting, so indexed code can never inject markup.
(function () {
    const vscode = acquireVsCodeApi();
    const messages = document.getElementById("messages");
    const input = document.getElementById("input");
    const sendBtn = document.getElementById("send");
    const stopBtn = document.getElementById("stop");
    const language = document.getElementById("language");
    const chunkType = document.getElementById("chunkType");

    let current = null; // { el, body, text, sourcesEl }
    let busy = false;

    // ---------- persistence (survives the view being hidden or VS Code reloading) ----------
    const saved = vscode.getState() || { history: [] };
    const history = saved.history || [];
    function persist() {
        vscode.setState({ history: history.slice(-50) });
    }

    // ---------- safe markdown ----------
    function escapeHtml(text) {
        return String(text ?? "")
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function renderInline(escaped) {
        return escaped
            .replace(/`([^`]+)`/g, "<code>$1</code>")
            .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
            .replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<em>$2</em>");
    }

    function renderProse(escaped) {
        const out = [];
        let list = null;
        for (const line of escaped.split("\n")) {
            const item = line.match(/^\s*([-*]|\d+\.)\s+(.*)$/);
            if (item) {
                const tag = /\d/.test(item[1]) ? "ol" : "ul";
                if (list !== tag) {
                    if (list) out.push(`</${list}>`);
                    out.push(`<${tag}>`);
                    list = tag;
                }
                out.push(`<li>${renderInline(item[2])}</li>`);
                continue;
            }
            if (list) {
                out.push(`</${list}>`);
                list = null;
            }
            const heading = line.match(/^(#{1,4}) (.*)$/);
            if (heading) {
                out.push(`<h${heading[1].length + 2}>${renderInline(heading[2])}</h${heading[1].length + 2}>`);
            } else if (line.trim()) {
                out.push(`<p>${renderInline(line)}</p>`);
            }
        }
        if (list) out.push(`</${list}>`);
        return out.join("");
    }

    function renderMarkdown(text) {
        return String(text ?? "").split("```").map((part, i) => {
            if (i % 2 === 0) return renderProse(escapeHtml(part));
            const nl = part.indexOf("\n");
            const lang = (nl >= 0 ? part.slice(0, nl) : "").trim().replace(/[^\w-]/g, "");
            const code = nl >= 0 ? part.slice(nl + 1) : part;
            return `<pre><code class="language-${lang}">${escapeHtml(code)}</code></pre>`;
        }).join("");
    }

    // ---------- DOM helpers ----------
    function hideWelcome() {
        const w = document.getElementById("welcome");
        if (w) w.remove();
    }

    function scrollDown() {
        messages.scrollTop = messages.scrollHeight;
    }

    function addMessage(role, text, about) {
        hideWelcome();
        const el = document.createElement("div");
        el.className = `msg ${role}`;
        if (about) {
            const tag = document.createElement("div");
            tag.className = "about";
            tag.textContent = `About ${about}`;
            el.appendChild(tag);
        }
        const body = document.createElement("div");
        body.className = "body";
        if (role === "user") body.textContent = text;
        else body.innerHTML = renderMarkdown(text);
        el.appendChild(body);
        messages.appendChild(el);
        scrollDown();
        return { el, body };
    }

    function renderSources(container, sources) {
        container.innerHTML = "";
        if (!sources || !sources.length) return;
        const details = document.createElement("details");
        details.className = "sources";
        const summary = document.createElement("summary");
        summary.textContent = `Sources (${sources.length})`;
        details.appendChild(summary);
        for (const src of sources) {
            const row = document.createElement("div");
            row.className = "source";
            const link = document.createElement("a");
            link.href = "#";
            link.textContent = `${src.relPath}:${src.start}`;
            link.title = `Open ${src.file}`;
            link.addEventListener("click", (e) => {
                e.preventDefault();
                vscode.postMessage({ type: "openSource", file: src.file, start: src.start, end: src.end });
            });
            const meta = document.createElement("span");
            meta.className = "meta";
            meta.textContent = ` ${src.type} ${src.name}`;
            const code = document.createElement("details");
            const codeSummary = document.createElement("summary");
            codeSummary.textContent = "code";
            const pre = document.createElement("pre");
            pre.textContent = src.content;
            code.append(codeSummary, pre);
            row.append(link, meta, code);
            details.appendChild(row);
        }
        container.appendChild(details);
    }

    function setBusy(value) {
        busy = value;
        sendBtn.disabled = value;
        stopBtn.hidden = !value;
    }

    // ---------- restore history ----------
    for (const item of history) {
        const { el } = addMessage(item.role, item.text, item.about);
        if (item.sources) {
            const box = document.createElement("div");
            el.appendChild(box);
            renderSources(box, item.sources);
        }
        if (item.error) el.classList.add("error");
    }

    // ---------- outgoing ----------
    function send() {
        const text = input.value.trim();
        if (!text || busy) return;
        input.value = "";
        vscode.postMessage({ type: "ask", text, language: language.value, chunkType: chunkType.value });
    }

    sendBtn.addEventListener("click", send);
    stopBtn.addEventListener("click", () => vscode.postMessage({ type: "cancel" }));
    input.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            send();
        }
    });
    document.addEventListener("click", (e) => {
        const target = e.target.closest ? e.target.closest("[data-command]") : null;
        if (target) {
            e.preventDefault();
            vscode.postMessage({ type: "command", command: target.getAttribute("data-command") });
        }
    });

    // ---------- incoming ----------
    window.addEventListener("message", (event) => {
        const msg = event.data || {};
        switch (msg.type) {
            case "user":
                addMessage("user", msg.text, msg.about);
                history.push({ role: "user", text: msg.text, about: msg.about });
                persist();
                break;
            case "start": {
                setBusy(true);
                const { el, body } = addMessage("assistant", "");
                body.innerHTML = '<span class="thinking">Searching the index…</span>';
                const sourcesEl = document.createElement("div");
                el.appendChild(sourcesEl);
                current = { el, body, text: "", sourcesEl, sources: null };
                break;
            }
            case "sources":
                if (current) {
                    current.sources = msg.sources;
                    renderSources(current.sourcesEl, msg.sources);
                    if (!current.text) current.body.innerHTML = '<span class="thinking">Generating answer…</span>';
                    scrollDown();
                }
                break;
            case "token":
                if (current) {
                    current.text += msg.text;
                    current.body.innerHTML = renderMarkdown(current.text);
                    scrollDown();
                }
                break;
            case "done":
            case "cancelled":
            case "error":
                if (current) {
                    if (msg.type !== "done") {
                        const note = msg.type === "cancelled" ? "_Stopped._" : `**Error:** ${msg.text}`;
                        current.text = current.text ? `${current.text}\n\n${note}` : note;
                        current.body.innerHTML = renderMarkdown(current.text);
                        if (msg.type === "error") current.el.classList.add("error");
                        if (msg.command && /^autodoc\./.test(msg.command)) {
                            const link = document.createElement("a");
                            link.href = "#";
                            link.className = "action";
                            link.setAttribute("data-command", msg.command);
                            link.textContent = msg.commandLabel || "Fix";
                            current.body.appendChild(link);
                        }
                    } else if (!current.text) {
                        current.text = "_The model returned an empty answer._";
                        current.body.innerHTML = renderMarkdown(current.text);
                    }
                    history.push({ role: "assistant", text: current.text, sources: current.sources, error: msg.type === "error" });
                    persist();
                    current = null;
                }
                setBusy(false);
                break;
            case "clear":
                messages.innerHTML = "";
                history.length = 0;
                persist();
                current = null;
                setBusy(false);
                break;
        }
    });

    vscode.postMessage({ type: "ready" });
})();
