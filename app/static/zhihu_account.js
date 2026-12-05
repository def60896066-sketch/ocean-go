(() => {
  const button = document.getElementById('zhihu-account');
  const note = document.getElementById('zhihu-account-note');
  const path = '/auth/zhihu';
  const messages = {
    unavailable: '知乎登录暂不可用。',
    cancelled: '已取消知乎授权。',
    state: '知乎登录回调校验失败，请从工作台重新发起登录。',
    failed: '知乎登录未完成，请重试。',
  };

  function showNote(message) {
    note.textContent = message;
    note.hidden = !message;
  }

  const url = new URL(location.href);
  const outcome = url.searchParams.get('zhihu_login');
  if (outcome !== null) {
    url.searchParams.delete('zhihu_login');
    history.replaceState(history.state, '', url);
    if (Object.hasOwn(messages, outcome)) showNote(messages[outcome]);
  }

  let user = null;
  async function loadSession() {
    const response = await fetch(`${path}/session`, { cache: 'no-store' });
    if (!response.ok) throw new Error('Session unavailable');
    const session = await response.json();
    user = session.user;
    button.hidden = !session.enabled || session.origin !== location.origin;
    button.textContent = user ? '退出知乎' : '知乎登录';
    button.title = user ? `已登录知乎 · ${user.name}` : '';
    return session;
  }

  button.addEventListener('click', async () => {
    if (!user) {
      location.assign(`${path}/login`);
      return;
    }
    button.disabled = true;
    try {
      const response = await fetch(`${path}/logout`, { method: 'POST', headers: { 'X-Ocean-Auth': 'logout' } });
      if (!response.ok) throw new Error('Logout failed');
      await loadSession();
      showNote('已退出知乎。');
    } catch {
      showNote('暂时无法刷新知乎登录状态，请重试。');
    } finally {
      button.disabled = false;
    }
  });

  loadSession().then(() => {
    if (outcome === 'ok') showNote(user ? `已登录知乎 · ${user.name}` : messages.failed);
  }).catch(() => {
    if (outcome === 'ok') showNote(messages.failed);
  });
})();
