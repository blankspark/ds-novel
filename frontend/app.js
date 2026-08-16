const MODE_KEY = "xuguang.mode";
const state = {
  conversations: [],
  activeId: null,
  streaming: false,
  controller: null,
  autoScroll: true,
};

const el = {
  list: document.querySelector("#conversationList"),
  messages: document.querySelector("#messages"),
  welcome: document.querySelector("#welcome"),
  form: document.querySelector("#chatForm"),
  input: document.querySelector("#messageInput"),
  send: document.querySelector("#sendButton"),
  stop: document.querySelector("#stopButton"),
  jumpBottom: document.querySelector("#jumpBottomButton"),
  title: document.querySelector("#conversationTitle"),
  mode: document.querySelector("#modeSelect"),
  modelName: document.querySelector("#modelName"),
  modelStatus: document.querySelector("#modelStatus"),
  statusDot: document.querySelector("#statusDot"),
  sidebar: document.querySelector("#sidebar"),
  toast: document.querySelector("#toast"),
};

bootstrap();

async function bootstrap() {
  el.mode.value = localStorage.getItem(MODE_KEY) || "draft";
  await Promise.all([checkHealth(), loadSessionList()]);
  if (state.conversations[0]) {
    await selectConversation(state.conversations[0].id, false);
  } else {
    renderConversationList();
    renderActiveConversation();
  }
}

el.form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const content = el.input.value.trim();
  if (!content || state.streaming) return;
  await sendMessage(content);
});

el.input.addEventListener("input", resizeComposer);
el.input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    el.form.requestSubmit();
  }
});

el.messages.addEventListener("scroll", () => {
  const distance = el.messages.scrollHeight - el.messages.scrollTop - el.messages.clientHeight;
  state.autoScroll = distance < 100;
  el.jumpBottom.hidden = distance < 180;
});
el.jumpBottom.addEventListener("click", () => scrollToBottom(true));
el.stop.addEventListener("click", () => state.controller?.abort());
el.mode.addEventListener("change", () => localStorage.setItem(MODE_KEY, el.mode.value));
document.querySelector("#newChatButton").addEventListener("click", startNewConversation);
document.querySelector("#mobileMenuButton").addEventListener("click", () => el.sidebar.classList.toggle("open"));
document.querySelectorAll("[data-prompt]").forEach((button) => {
  button.addEventListener("click", () => {
    el.input.value = button.dataset.prompt;
    resizeComposer();
    el.input.focus();
  });
});

async function checkHealth() {
  try {
    const response = await fetch("/api/health");
    if (!response.ok) throw new Error("服务不可用");
    const data = await response.json();
    el.modelName.textContent = data.model;
    el.modelStatus.textContent = data.configured ? "模型与记忆已就绪" : "等待配置密钥";
    el.statusDot.className = `status-dot ${data.configured ? "ready" : "error"}`;
  } catch (error) {
    el.modelName.textContent = "连接失败";
    el.modelStatus.textContent = error.message;
    el.statusDot.className = "status-dot error";
  }
}

async function loadSessionList() {
  try {
    const response = await fetch("/api/sessions");
    if (!response.ok) throw new Error("历史记录加载失败");
    const data = await response.json();
    const active = activeConversation();
    state.conversations = (data.sessions || []).map((summary) => (
      active?.id === summary.id && active.messages ? { ...summary, messages: active.messages } : summary
    ));
    renderConversationList();
  } catch (error) {
    showToast(error.message);
  }
}

async function selectConversation(sessionId, smooth = true) {
  if (state.streaming) return showToast("请先停止当前生成");
  try {
    const response = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
    if (!response.ok) throw new Error("无法读取这段历史");
    const session = await response.json();
    const index = state.conversations.findIndex((item) => item.id === session.id);
    if (index >= 0) state.conversations[index] = session;
    else state.conversations.unshift(session);
    state.activeId = session.id;
    renderConversationList();
    renderActiveConversation();
    el.sidebar.classList.remove("open");
    scrollToBottom(true, smooth);
  } catch (error) {
    showToast(error.message);
  }
}

async function sendMessage(content) {
  let conversation = activeConversation();
  if (!conversation) {
    conversation = {
      id: crypto.randomUUID(),
      title: createTitle(content),
      messages: [],
      updated_at: new Date().toISOString(),
    };
    state.conversations.unshift(conversation);
    state.activeId = conversation.id;
  }

  conversation.messages ||= [];
  conversation.messages.push({ role: "user", content });
  conversation.updated_at = new Date().toISOString();
  if (conversation.messages.length === 1) conversation.title = createTitle(content);
  renderConversationList();
  removeWelcome();
  appendUserMessage(content);

  el.input.value = "";
  resizeComposer();
  setStreaming(true);
  state.autoScroll = true;
  scrollToBottom(true);

  const view = appendAssistantMessage();
  const controller = new AbortController();
  state.controller = controller;
  let answer = "";

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: conversation.id, content, mode: el.mode.value }),
      signal: controller.signal,
    });
    if (!response.ok) {
      const detail = await response.text();
      throw new Error(`请求失败 (${response.status}) ${detail.slice(0, 180)}`);
    }
    if (!response.body) throw new Error("浏览器未收到流式响应");

    for await (const streamEvent of readNdjson(response.body)) {
      answer = handleStreamEvent(streamEvent, view, answer);
    }
  } catch (error) {
    if (error.name === "AbortError") {
      view.notice.textContent = "已停止生成";
      view.notice.hidden = false;
    } else {
      showError(view, error.message);
    }
  } finally {
    view.cursor.remove();
    finishReasoning(view);
    finishTools(view);
    setStreaming(false);
    await loadSessionList();
    await selectConversation(conversation.id, false);
  }
}

async function* readNdjson(stream) {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";
    for (const line of lines) {
      if (line.trim()) yield JSON.parse(line);
    }
    if (done) break;
  }
  if (buffer.trim()) yield JSON.parse(buffer);
}

function handleStreamEvent(streamEvent, view, answer) {
  switch (streamEvent.type) {
    case "reasoning-start":
      view.reasoning.hidden = false;
      view.reasoning.open = true;
      view.reasoningTitle.textContent = streamEvent.title || "思考过程";
      break;
    case "reasoning-delta":
      view.reasoning.hidden = false;
      view.reasoningText.textContent += streamEvent.delta || "";
      break;
    case "reasoning-end":
      finishReasoning(view);
      break;
    case "text-delta":
      answer += streamEvent.delta || "";
      view.answer.innerHTML = renderMarkdown(answer);
      break;
    case "tool-delta":
      updateTool(view, streamEvent);
      break;
    case "tool-end":
      finishTool(view, streamEvent.id);
      break;
    case "notice":
      view.notice.textContent = streamEvent.message;
      view.notice.hidden = false;
      break;
    case "error":
      showError(view, streamEvent.message || "生成失败");
      break;
  }
  scrollToBottom();
  return answer;
}

function appendUserMessage(content) {
  const row = document.createElement("article");
  row.className = "message-row user";
  row.innerHTML = `<div class="message-content"><div class="message-role">YOU · 作者</div><div class="user-bubble"></div></div>`;
  row.querySelector(".user-bubble").textContent = content;
  el.messages.append(row);
}

function appendAssistantMessage(initialContent = "", initialReasoning = "") {
  const row = document.createElement("article");
  row.className = "message-row assistant";
  row.innerHTML = `
    <div class="avatar">叙</div>
    <div class="message-content">
      <div class="message-role">XUGUANG · 叙光</div>
      <details class="reasoning-card" hidden open>
        <summary><span class="reasoning-icon">✦</span><span class="reasoning-title">思考过程</span><span class="reasoning-state streaming">思考中</span></summary>
        <div class="reasoning-body"></div>
      </details>
      <div class="tools"></div>
      <div class="markdown-body answer"></div><span class="cursor"></span>
      <div class="notice" hidden></div>
    </div>`;
  el.messages.append(row);
  const view = {
    row,
    reasoning: row.querySelector(".reasoning-card"),
    reasoningTitle: row.querySelector(".reasoning-title"),
    reasoningState: row.querySelector(".reasoning-state"),
    reasoningText: row.querySelector(".reasoning-body"),
    tools: row.querySelector(".tools"),
    toolMap: new Map(),
    answer: row.querySelector(".answer"),
    cursor: row.querySelector(".cursor"),
    notice: row.querySelector(".notice"),
  };
  if (initialReasoning) {
    view.reasoning.hidden = false;
    view.reasoningText.textContent = initialReasoning;
    finishReasoning(view);
  }
  if (initialContent || initialReasoning) {
    view.answer.innerHTML = renderMarkdown(initialContent);
    view.cursor.remove();
  }
  return view;
}

function finishReasoning(view) {
  view.reasoningState.textContent = "已完成";
  view.reasoningState.classList.remove("streaming");
  if (view.reasoningText.textContent.trim()) view.reasoning.open = false;
}

function updateTool(view, streamEvent) {
  const id = streamEvent.id || "tool";
  let tool = view.toolMap.get(id);
  if (!tool) {
    const card = document.createElement("div");
    card.className = "tool-card";
    card.innerHTML = `<div class="tool-head"><span class="tool-glyph">⌘</span><strong>工具</strong><span class="tool-status">调用中</span></div><pre class="tool-args"></pre>`;
    view.tools.append(card);
    tool = { name: card.querySelector("strong"), status: card.querySelector(".tool-status"), args: card.querySelector(".tool-args") };
    view.toolMap.set(id, tool);
  }
  if (streamEvent.name) tool.name.textContent = humanizeToolName(streamEvent.name);
  if (streamEvent.arguments) tool.args.textContent += streamEvent.arguments;
}

function finishTool(view, id) {
  const tool = view.toolMap.get(id);
  if (tool) tool.status.textContent = "已完成";
}

function finishTools(view) {
  for (const tool of view.toolMap.values()) tool.status.textContent = "已完成";
}

function humanizeToolName(name) {
  return String(name).replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function showError(view, message) {
  const error = document.createElement("div");
  error.className = "message-error";
  error.textContent = message;
  view.answer.after(error);
}

function renderActiveConversation() {
  el.messages.querySelectorAll(".message-row").forEach((node) => node.remove());
  const conversation = activeConversation();
  el.title.textContent = conversation?.title || "未命名的故事";
  if (!conversation?.messages?.length) {
    if (!el.welcome.isConnected) el.messages.append(el.welcome);
    el.welcome.hidden = false;
    return;
  }
  removeWelcome();
  for (const message of conversation.messages) {
    if (message.role === "user") appendUserMessage(message.content);
    else appendAssistantMessage(message.content || "", message.reasoning || "");
  }
}

function renderConversationList() {
  el.list.innerHTML = "";
  if (!state.conversations.length) {
    el.list.innerHTML = `<div class="conversation-empty">还没有写下第一句话</div>`;
    return;
  }
  for (const conversation of state.conversations) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `conversation-item${conversation.id === state.activeId ? " active" : ""}`;
    button.textContent = conversation.title;
    button.title = conversation.title;
    button.addEventListener("click", () => selectConversation(conversation.id));
    el.list.append(button);
  }
}

function startNewConversation() {
  if (state.streaming) return showToast("请先停止当前生成");
  state.activeId = null;
  renderConversationList();
  renderActiveConversation();
  el.input.focus();
  el.sidebar.classList.remove("open");
}

function activeConversation() {
  return state.conversations.find((item) => item.id === state.activeId) || null;
}

function removeWelcome() {
  el.welcome.hidden = true;
}

function createTitle(content) {
  return content.replace(/\s+/g, " ").slice(0, 28) + (content.length > 28 ? "…" : "");
}

function setStreaming(value) {
  state.streaming = value;
  el.send.disabled = value;
  el.stop.hidden = !value;
  el.send.hidden = value;
  if (!value) state.controller = null;
}

function resizeComposer() {
  el.input.style.height = "auto";
  el.input.style.height = `${Math.min(el.input.scrollHeight, 190)}px`;
}

function scrollToBottom(force = false, smooth = true) {
  if (!force && !state.autoScroll) return;
  state.autoScroll = true;
  requestAnimationFrame(() => el.messages.scrollTo({
    top: el.messages.scrollHeight,
    behavior: smooth ? "smooth" : "auto",
  }));
}

function showToast(message) {
  el.toast.textContent = message;
  el.toast.hidden = false;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => { el.toast.hidden = true; }, 2400);
}

function renderMarkdown(source) {
  const escaped = escapeHtml(source);
  const codeBlocks = [];
  let text = escaped.replace(/```(?:\w+)?\n?([\s\S]*?)```/g, (_, code) => {
    const index = codeBlocks.push(`<pre><code>${code.trim()}</code></pre>`) - 1;
    return `\n@@CODE${index}@@\n`;
  });
  text = text
    .replace(/^### (.+)$/gm, "<h3>$1</h3>")
    .replace(/^## (.+)$/gm, "<h2>$1</h2>")
    .replace(/^# (.+)$/gm, "<h1>$1</h1>")
    .replace(/^&gt; (.+)$/gm, "<blockquote>$1</blockquote>")
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>");

  const blocks = text.split(/\n{2,}/).map((block) => {
    const trimmed = block.trim();
    if (!trimmed) return "";
    if (/^@@CODE\d+@@$/.test(trimmed) || /^<(h\d|blockquote)/.test(trimmed)) return trimmed;
    const lines = trimmed.split("\n");
    if (lines.every((line) => /^[-*] /.test(line))) {
      return `<ul>${lines.map((line) => `<li>${line.slice(2)}</li>`).join("")}</ul>`;
    }
    if (lines.every((line) => /^\d+\. /.test(line))) {
      return `<ol>${lines.map((line) => `<li>${line.replace(/^\d+\. /, "")}</li>`).join("")}</ol>`;
    }
    return `<p>${trimmed.replaceAll("\n", "<br>")}</p>`;
  }).join("");
  return blocks.replace(/@@CODE(\d+)@@/g, (_, index) => codeBlocks[Number(index)] || "");
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" })[char]);
}
