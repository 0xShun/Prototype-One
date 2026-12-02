(function () {
  const script = document.currentScript;
  const chat = document.querySelector('[data-live-thread]');
  const list = document.getElementById('live-message-list');
  const link = document.getElementById('live-messages-link');
  if (!script || !link) return;

  let cursor = chat ? Array.from(chat.querySelectorAll('[data-message-id]')).reduce((last, row) => Math.max(last, Number(row.dataset.messageId)), 0) : 0;
  let busy = false;
  let stopped = false;
  let timer;
  let listHtml = null;
  const status = chat || list ? document.createElement('p') : null;
  const refreshButton = document.querySelector('[data-live-refresh]');
  if (status) {
    status.className = 'live-message-status';
    status.setAttribute('role', 'status');
    status.hidden = true;
    if (chat) {
      const header = chat.closest('.chat-room')?.querySelector('.chat-room__header');
      if (header) header.insertAdjacentElement('afterend', status);
      else chat.insertAdjacentElement('beforebegin', status);
    } else {
      list.insertAdjacentElement('beforebegin', status);
    }
  }

  function badge(count) {
    let node = link.querySelector('.top-nav__badge');
    if (!count) {
      if (node) node.remove();
      return;
    }
    if (!node) {
      node = document.createElement('span');
      node.className = 'top-nav__badge';
      link.appendChild(node);
    }
    node.textContent = String(count);
    node.setAttribute('aria-label', count + ' unread messages');
  }

  function addMessage(message) {
    if (chat.querySelector('[data-message-id="' + message.id + '"]')) return;
    const previous = chat.querySelector('[data-message-id]:last-of-type');
    if (chat.dataset.liveGrouped && (!previous || previous.dataset.messageDate !== message.date)) {
      const separator = document.createElement('div');
      separator.className = 'chat-day-separator';
      const label = document.createElement('span');
      label.textContent = message.date_label;
      separator.appendChild(label);
      chat.appendChild(separator);
    }
    const row = document.createElement('div');
    row.dataset.messageId = message.id;
    row.dataset.messageDate = message.date;
    const system = message.sender === 'StudentSense';
    row.className = 'chat-row ' + (system ? 'chat-row--system' : message.sender === chat.dataset.liveRole ? 'chat-row--outgoing' : 'chat-row--incoming');
    const bubble = document.createElement('div');
    bubble.className = 'chat-bubble';
    if (system) {
      bubble.classList.add('chat-bubble--system');
      if (message.system_style) bubble.classList.add(message.system_style);
    }
    const meta = document.createElement('div');
    meta.className = 'chat-bubble__meta';
    const sender = document.createElement('span');
    sender.textContent = message.sender;
    meta.appendChild(sender);
    const body = document.createElement('p');
    body.textContent = message.body;
    const time = document.createElement('time');
    time.className = 'chat-bubble__time';
    time.textContent = chat.dataset.liveGrouped ? message.short_time : message.time;
    bubble.append(meta, body, time);
    row.appendChild(bubble);
    chat.appendChild(row);
  }

  async function poll() {
    if (busy || stopped || document.hidden) return;
    busy = true;
    const form = new URLSearchParams();
    if (chat) {
      form.set('thread', chat.dataset.liveThread);
      form.set('after', String(cursor));
    }
    if (list) {
      form.set('list', '1');
      form.set('q', list.dataset.search);
    }
    try {
      const response = await fetch(script.dataset.updatesUrl, {
        method: 'POST',
        headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': script.dataset.csrf},
        body: form,
        cache: 'no-store',
      });
      if (!response.ok) {
        if (response.status === 401 || response.status === 403) {
          stopped = true;
          throw new Error('Live updates stopped. Please sign in again or reopen this conversation.');
        }
        throw new Error('Live updates are temporarily unavailable. Retrying…');
      }
      const data = await response.json();
      if (chat) {
        const nearBottom = chat.scrollHeight - chat.scrollTop - chat.clientHeight < 80;
        data.messages.forEach(message => {
          addMessage(message);
          cursor = Math.max(cursor, message.id);
        });
        if (nearBottom && data.messages.length) chat.scrollTop = chat.scrollHeight;
      }
      if (list && data.list_html !== listHtml && !list.contains(document.activeElement)) {
        list.innerHTML = data.list_html;
        listHtml = data.list_html;
      }
      badge(data.unread);
      if (status) status.hidden = true;
      if (chat && data.messages.length === 100) {
        busy = false;
        return poll();
      }
    } catch (error) {
      if (status) {
        status.textContent = stopped ? error.message : 'Live updates are temporarily unavailable. Retrying…';
        status.hidden = false;
      }
    } finally {
      busy = false;
    }
    if (!stopped) timer = setTimeout(poll, chat || list ? 3000 : 15000);
  }

  document.addEventListener('visibilitychange', () => {
    clearTimeout(timer);
    if (!document.hidden) poll();
  });
  window.addEventListener('online', () => {
    clearTimeout(timer);
    poll();
  });
  if (refreshButton) {
    refreshButton.addEventListener('click', () => {
      clearTimeout(timer);
      poll();
    });
  }
  if (chat) chat.scrollTop = chat.scrollHeight;
  poll();
})();
