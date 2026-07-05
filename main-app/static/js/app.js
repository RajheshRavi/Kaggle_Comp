document.addEventListener('DOMContentLoaded', () => {

    /* ---------------------------
       STATE STORAGE
    ---------------------------- */
    const STORAGE_KEY = "ai_dashboard_state";

    function saveState(state) {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
    }

    function loadState() {
        try {
            return JSON.parse(localStorage.getItem(STORAGE_KEY)) || null;
        } catch {
            return null;
        }
    }

    /* ---------------------------
       TAB SYSTEM
    ---------------------------- */
    const menuItems = document.querySelectorAll('.menu-item');
    const tabPanes = document.querySelectorAll('.tab-pane');
    const tabTitle = document.getElementById('tab-title');
    const tabSubtitle = document.getElementById('tab-subtitle');

    const ragToggle = document.getElementById('rag-toggle');
    const automationToggle = document.getElementById('automation-toggle');
    const webSearchToggle = document.getElementById('web-search-toggle');

    const tabMetadata = {
        chat: {
            title: 'AI Chat Assistant',
            subtitle: 'Interact with your local LLM'
        },
        rag: {
            title: 'Knowledge Base (RAG)',
            subtitle: 'Manage your vector store and documents'
        },
        automation: {
            title: 'Automation Hub',
            subtitle: 'Daily routines, news summaries, and AI planning'
        }
    };

    function activateTab(tabName, skipSave = false) {

        menuItems.forEach(btn => {
            btn.classList.toggle('active', btn.dataset.tab === tabName);
        });

        tabPanes.forEach(pane => {
            pane.classList.remove('active', 'tab-enter');

            if (pane.id === `tab-${tabName}`) {
                pane.classList.add('active');

                requestAnimationFrame(() => {
                    pane.classList.add('tab-enter');
                });
            }
        });

        tabTitle.textContent = tabMetadata[tabName].title;
        tabSubtitle.textContent = tabMetadata[tabName].subtitle;

        if (tabName === 'rag') fetchRagStatus();
        if (tabName === 'automation') {
            fetchTodos();
            fetchNewsSummaries(false);
        }

        const state = {
            tab: tabName,
            rag: ragToggle.checked,
            automation: automationToggle.checked,
            web: webSearchToggle.checked
        };

        if (!skipSave) saveState(state);
    }

    /* ---------------------------
       SIDEBAR CLICK HANDLER
    ---------------------------- */
    menuItems.forEach(item => {

        item.addEventListener('click', () => {

            const tab = item.dataset.tab;

            if (tab === 'chat') {
                ragToggle.checked = false;
                automationToggle.checked = false;
            }

            if (tab === 'rag') {
                ragToggle.checked = true;
                automationToggle.checked = false;
            }

            if (tab === 'automation') {
                automationToggle.checked = true;
                ragToggle.checked = false;
            }

            activateTab(tab);

        });

    });

    /* ---------------------------
       MUTUAL EXCLUSION + SYNC
    ---------------------------- */
    function setupMutualExclusion(toggles) {

        toggles.forEach(toggle => {

            if (!toggle) return;

            toggle.addEventListener('change', () => {

                if (toggle.checked) {

                    toggles.forEach(other => {
                        if (other && other !== toggle) {
                            other.checked = false;
                        }
                    });

                    if (toggle === ragToggle) activateTab('rag');
                    if (toggle === automationToggle) activateTab('automation');

                } else {

                    if (
                        toggle === ragToggle ||
                        toggle === automationToggle
                    ) {
                        if (!ragToggle.checked && !automationToggle.checked) {
                            activateTab('chat');
                        }
                    }
                }

            });

        });

    }

    setupMutualExclusion([
        ragToggle,
        automationToggle,
        webSearchToggle
    ]);

    /* ---------------------------
       CHAT MODULE
    ---------------------------- */
    const chatForm = document.getElementById('chat-form');
    const chatInput = document.getElementById('chat-input');
    const chatMessages = document.getElementById('chat-messages');

    chatForm.addEventListener('submit', async (e) => {
        e.preventDefault();

        const text = chatInput.value.trim();
        if (!text) return;

        appendMessage('user', text);
        chatInput.value = '';

        const loadingId = appendMessage(
            'assistant',
            '<i class="fa-solid fa-circle-notch spin-anim"></i> Thinking...',
            true
        );

        try {
            const response = await fetch('/api/chat', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    message: text,
                    use_rag: ragToggle.checked,
                    use_automation: automationToggle.checked,
                    use_web_search: webSearchToggle.checked
                })
            });

            const data = await response.json();

            removeMessage(loadingId);
            appendMessage('assistant', data.response || 'No response received.');

        } catch (err) {
            removeMessage(loadingId);
            appendMessage('assistant', 'Error: ' + err.message);
        }
    });

    function appendMessage(sender, content, isHtml = false) {
        const id = 'msg-' + Date.now() + Math.random().toString(36).substring(2, 6);

        const div = document.createElement('div');
        div.className = `message ${sender}`;
        div.id = id;

        const icon = sender === 'user' ? 'fa-user' : 'fa-robot';

        div.innerHTML = `
            <div class="message-avatar"><i class="fa-solid ${icon}"></i></div>
            <div class="message-content">
                <p>${isHtml ? content : escapeHtml(content)}</p>
            </div>
        `;

        chatMessages.appendChild(div);
        chatMessages.scrollTop = chatMessages.scrollHeight;

        return id;
    }

    function removeMessage(id) {
        const el = document.getElementById(id);
        if (el) el.remove();
    }

    function escapeHtml(text) {
        return text.replace(/[&<>"']/g, m => ({
            '&': '&amp;',
            '<': '&lt;',
            '>': '&gt;',
            '"': '&quot;',
            "'": '&#039;'
        }[m]));
    }

    /* ---------------------------
       RAG MODULE
    ---------------------------- */
    const btnIngest = document.getElementById('btn-ingest');
    const ragDocsCount = document.getElementById('rag-docs-count');
    const ragChunksCount = document.getElementById('rag-chunks-count');
    const ragFilesTable = document.getElementById('rag-files-table').querySelector('tbody');
    const ragQueryInput = document.getElementById('rag-query-input');
    const ragQueryBtn = document.getElementById('btn-rag-query');
    const ragQueryResponse = document.getElementById('rag-query-response');
    const ragChatForm = document.getElementById("rag-chat-form");
    const ragChatInput = document.getElementById("rag-chat-input");
    const ragChatMessages = document.getElementById("rag-chat-messages");

    function appendRagMessage(sender, text, isHtml = false) {

        const div = document.createElement("div");
        div.className = `message ${sender}`;

        const icon = sender === "user"
            ? "fa-user"
            : "fa-database";

        div.innerHTML = `
            <div class="message-avatar">
                <i class="fa-solid ${icon}"></i>
            </div>

            <div class="message-content">
                <p>${isHtml ? text : escapeHtml(text)}</p>
            </div>
        `;

        ragChatMessages.appendChild(div);
        ragChatMessages.scrollTop = ragChatMessages.scrollHeight;

        return div;
    }

    ragChatForm.addEventListener("submit", async (e) => {
        e.preventDefault();

        const question = ragChatInput.value.trim();

        if (!question) return;

        appendRagMessage("user", question);

        ragChatInput.value = "";

        const loading = appendRagMessage(
            "assistant",
            '<i class="fa-solid fa-spinner spin-anim"></i> Searching your documents...',
            true
        );

        try {

            const response = await fetch("/api/rag/query", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    query: question
                })
            });

            const data = await response.json();

            loading.remove();

            appendRagMessage(
                "assistant",
                data.response || "No answer found."
            );

        } catch (err) {

            loading.remove();

            if (data.response) {
            appendRagMessage("assistant", data.response);
        } else if (data.detail) {
            appendRagMessage("assistant", `Error: ${data.detail}`);
        } else {
            appendRagMessage(
                "assistant",
                JSON.stringify(data, null, 2)
            );
        }
        }

    });

    async function queryRAG() {
        const query = ragQueryInput.value.trim();
        if (!query) return;

        ragQueryResponse.innerHTML = `
            <p><i class="fa-solid fa-spinner spin-anim"></i> Searching documents...</p>
        `;

        try {
            const res = await fetch('http://localhost:8000/query', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({ query })
            });

            const data = await res.json();

            ragQueryResponse.textContent = data.response || "No response received.";

        } catch (err) {
            ragQueryResponse.innerHTML = `
                <p style="color:red;">Failed to connect to RAG service: ${err.message}</p>
            `;
        }
    }

    ragQueryBtn.addEventListener('click', queryRAG);

    ragQueryInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            queryRAG();
        }
    });

    btnIngest.addEventListener('click', async () => {
        const old = btnIngest.innerHTML;
        btnIngest.disabled = true;
        btnIngest.innerHTML = 'Indexing...';

        try {
            const res = await fetch('/api/rag/ingest', { method: 'POST' });
            const data = await res.json();
            alert(data.message || 'Done');
            fetchRagStatus();
        } finally {
            btnIngest.disabled = false;
            btnIngest.innerHTML = old;
        }
    });

    async function fetchRagStatus() {
        try {
            const res = await fetch('/api/rag/status');
            const data = await res.json();

            ragDocsCount.textContent = data.total_files || 0;
            ragChunksCount.textContent = data.total_chunks || 0;

            ragFilesTable.innerHTML = '';

            if (data.files?.length) {
                data.files.forEach(f => {
                    const tr = document.createElement('tr');
                    tr.innerHTML = `
                        <td>${escapeHtml(f)}</td>
                        <td><span class="status-badge success">Indexed</span></td>
                    `;
                    ragFilesTable.appendChild(tr);
                });
            } else {
                ragFilesTable.innerHTML = `
                    <tr><td colspan="2">No files indexed yet</td></tr>
                `;
            }

        } catch (e) {
            console.error(e);
        }
    }

    /* ---------------------------
       AUTOMATION MODULE
    ---------------------------- */
    const todoForm = document.getElementById('todo-form');
    //const todoTitleInput = document.getElementById('todo-title');
    //const todoPriorityInput = document.getElementById('todo-priority');
    //const todoDateInput = document.getElementById('todo-date');
    //const todoList = document.getElementById('todo-list');

    const btnPrioritize = document.getElementById('btn-prioritize');
    //const aiPlanContent = document.getElementById('ai-plan-content');

    const btnFetchNews = document.getElementById('btn-fetch-news');
    //const newsList = document.getElementById('news-list');

    async function fetchTodos() {
        const res = await fetch('/api/todo');
        const todos = await res.json();
        const todoList = document.getElementById('todo-list');
        todoList.innerHTML = '';

        if (!todos.length) {
            todoList.innerHTML = '<p class="empty-state">No tasks</p>';
            return;
        }

        todos.forEach(todo => {
            const div = document.createElement('div');
            div.className = 'todo-item';

            div.innerHTML = `
                <span>${escapeHtml(todo.title)}</span>
            `;

            todoList.appendChild(div);
        });
    }

    todoForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const todoTitleInput = document.getElementById('todo-title');
        const title = todoTitleInput.value.trim();
        const todoPriorityInput = document.getElementById('todo-priority');
        const todoDateInput = document.getElementById('todo-date');
        console.log(todoTitleInput, title, todoPriorityInput.value, todoDateInput.value )
        //if (!title) return;

        const res = await fetch('http://localhost:8000/api/todo', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                title,
                priority: todoPriorityInput.value,
                due_date: todoDateInput.value
            })
        });

        todoTitleInput.value = '';
        fetchTodos();
    });

    btnPrioritize.addEventListener('click', async () => {
        const aiPlanContent = document.getElementById('ai-plan-content');
        aiPlanContent.textContent = 'Planning...';

        const res = await fetch('/api/prioritize', { method: 'POST' });
        const data = await res.json();

        aiPlanContent.textContent = data.plan || 'No plan';
    });

    async function fetchNewsSummaries() {
        const res = await fetch('/api/news');
        const news = await res.json();
        const newsList = document.getElementById('news-list');

        newsList.innerHTML = '';

        news.forEach(n => {
            const div = document.createElement('div');
            div.className = 'news-card';

            div.innerHTML = `
                <a href="${n.link}" target="_blank">${escapeHtml(n.title)}</a>
                <p>${escapeHtml(n.summary)}</p>
            `;

            newsList.appendChild(div);
        });
    }

    btnFetchNews.addEventListener('click', () => fetchNewsSummaries());

    /* ---------------------------
       PERSIST STATE ON LOAD
    ---------------------------- */
    const saved = loadState();

    if (saved) {

        ragToggle.checked = saved.rag;
        automationToggle.checked = saved.automation;
        webSearchToggle.checked = saved.web;

        activateTab(saved.tab || 'chat', true);

    } else {
        activateTab('chat', true);
    }

    /* ---------------------------
       KEYBOARD SHORTCUTS
    ---------------------------- */
    document.addEventListener('keydown', (e) => {

        if (!e.ctrlKey) return;

        if (e.key === '1') activateTab('chat');

        if (e.key === '2') {
            ragToggle.checked = true;
            automationToggle.checked = false;
            activateTab('rag');
        }

        if (e.key === '3') {
            automationToggle.checked = true;
            ragToggle.checked = false;
            activateTab('automation');
        }
    });

    /* ---------------------------
       HEALTH CHECK
    ---------------------------- */
    async function checkHealth() {
        try {
            const res = await fetch('/api/health');
            if (res.ok) {
                document.getElementById('ollama-status').textContent = 'System Online';
            }
        } catch {
            document.getElementById('ollama-status').textContent = 'Offline';
        }
    }

    checkHealth();
});