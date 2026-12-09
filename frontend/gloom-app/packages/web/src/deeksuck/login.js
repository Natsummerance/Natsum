// Extracted from deeksuck/web/app.js renderLogin; keep the original form and validation.
// Natsum owns only the enclosing dialog, same-origin transport and post-login transition.
import { h, iconButton, button, input, field } from './ui.js';
export function mountLogin(app, api, onUser, options = {}) {
  let loginInProgress = false;
  function renderLogin(registering = options.initialize === true, initialError = '') {
  const invite = input({ name: 'invitation_code', autocomplete: 'off', placeholder: '请输入管理员发放的邀请码', required: true, maxlength: 80, spellcheck: false, autocapitalize: 'none' });
  const username = input({ name: 'username', type: 'text', autocomplete: 'username', placeholder: '请输入用户名', required: true, maxlength: 20, spellcheck: false, autocapitalize: 'none' });
  const password = input({ name: 'password', type: 'password', autocomplete: registering ? 'new-password' : 'current-password', placeholder: registering ? '设置 8–128 位密码' : '请输入密码', required: true, minlength: registering ? 8 : 1, maxlength: 128 });
  const repeated = input({ name: 'confirm_password', type: 'password', autocomplete: 'new-password', placeholder: '请再次输入密码', required: true, minlength: 8, maxlength: 128 });
  const error = h('p', { class: 'form-error', role: 'alert' }, initialError);
  const action = options.initialize && registering ? '初始化本地账号' : registering ? '注册' : '登录';
  const submit = button(action, { type: 'submit', kind: 'primary', title: registering ? '每个邀请码只能注册一个普通成员账号' : '使用成员或管理员账户登录' });
  const showPassword = iconButton('eye', '显示密码', { onclick: () => { const visible = password.type === 'password'; password.type = visible ? 'text' : 'password'; showPassword.title = visible ? '隐藏密码' : '显示密码'; showPassword.setAttribute('aria-label', showPassword.title); showPassword.setAttribute('aria-pressed', String(visible)); } });
  const passwordField = field('密码', password);
  passwordField.append(h('div', { class: 'password-wrap' }, password, showPassword));
  const form = h('form', { class: 'login-form', onsubmit: async (event) => {
    event.preventDefault();
    if (loginInProgress) return;
    if (registering && password.value !== repeated.value) { error.textContent = '两次输入的密码不一致'; repeated.focus(); return; }
    loginInProgress = true; submit.disabled = true; submit.textContent = `正在${action}…`; error.textContent = '';
    try {
      if (registering) {
        const name = username.value.trim();
        await api(options.initialize ? '/api/setup' : '/api/register', { method: 'POST', body: options.initialize ? {username:name,password:password.value} : { invitation_code: invite.value.trim(), username: name, password: password.value } });
        password.value = ''; repeated.value = ''; invite.value = '';
        renderLogin(false, '注册成功，请登录');
        const next = app.querySelector('input[name="username"]'); if (next) next.value = name;
        return;
      }
      const session = await api('/api/login', { method: 'POST', body: { username: username.value.trim(), password: password.value } });
      password.value = '';

      if (!session.authenticated || !session.user) throw new Error('登录未建立，请重试。');
      if (app.isConnected) onUser(session.user);
    } catch (failure) { error.textContent = failure.message; password.focus(); }
    finally { loginInProgress = false; submit.disabled = false; submit.textContent = action; }
  } }, registering && !options.initialize && field('邀请码', invite, '管理员生成，默认 7 天有效；成功注册后立即失效'), field('用户名', username, registering ? (options.initialize ? '本地管理员，最多 12 字' : '最多 20 字，不含空白字符') : '使用管理员创建或邀请注册的用户名'), passwordField, registering && field('确认密码', repeated), error, submit, h('p', { class: 'login-subtle' }, registering ? '已有账号？' : '还没有账号？', ' ', h('a', { href: '#', onclick: event => { event.preventDefault(); if (!loginInProgress) renderLogin(!registering); }, class: 'auth-link', title: registering ? '返回登录' : '使用一次性邀请码注册' }, registering ? '立即登录' : '邀请码注册')));

    app.replaceChildren(form);
  }
  renderLogin();
}
