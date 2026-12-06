(() => {
  const button = document.getElementById('zhihu-account');
  const note = document.getElementById('zhihu-account-note');
  const path = '/auth/zhihu';
  const loopback = new Set(['localhost', '127.0.0.1', '[::1]']).has(location.hostname);
  const messages = {
    unavailable: '知乎登录暂不可用。',
    cancelled: '已取消知乎授权。',
    expired: '知乎登录请求已失效，请重新发起登录。',
    missing_state: '知乎回调未返回登录校验参数，请联系工作台管理员。',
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
  let loginOrigin = null;
  async function loadSession() {
    const response = await fetch(`${path}/session`, { cache: 'no-store' });
    if (!response.ok) throw new Error('Session unavailable');
    const session = await response.json();
    user = session.user;
    loginOrigin = session.enabled ? session.origin : null;
    button.hidden = !loopback && loginOrigin !== location.origin;
    button.textContent = user ? '退出知乎' : '知乎登录';
    button.title = user ? `已登录知乎 · ${user.name}` : '';
    return session;
  }

  button.addEventListener('click', async () => {
    if (!user) {
      if (!loginOrigin) {
        showNote('请在服务端配置知乎 OAuth 的 App ID、App Key 和赛事登记的回调地址。');
        return;
      }
      const login = new URL(`${path}/login`, loginOrigin);
      const current = new URL(location.href);
      login.searchParams.set('return_to', current.pathname + current.search);
      location.assign(login.href);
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
