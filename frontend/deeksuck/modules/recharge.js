import { api } from './api.js';
import { resource } from './pages.js';
import { h, button, iconButton, input, field, pageHeader, metric, number, date, panel, table, dialog, confirm, toast, copy } from './ui.js';

const money = (fen) => `¥${(fen / 100).toFixed(2)}`;
const stateNames = { pending: '待付款', submitted: '待核实', settling: '入账核对中', credited: '已入账' };
const orderPath = (id) => `/api/recharge/orders/${encodeURIComponent(id)}`;

function orderLabel(order) {
  return h('div', {}, order.name, h('div', { class: 'cell-secondary mono' }, order.order_code));
}

function payOrder(order, canScan, refresh) {
  const path = orderPath(order.id);
  const reference = input({ type: 'text', inputmode: 'numeric', pattern: '[0-9]{16,40}', required: true, autocomplete: 'off' });
  const submit = button('提交付款流水', { type: 'submit', kind: 'primary' });
  const copyCode = button('复制订单号', { class: 'button small', onclick: async () => {
    await copy(order.order_code); toast('订单号已复制');
  } });
  return h('div', { class: 'recharge-checkout' },
    canScan && h('div', { class: 'recharge-qr-box' },
      h('img', { src: '/natsum-files/v1/natsum/site-resource?path='+encodeURIComponent(path+'/qr'), width: 230, height: 230, alt: 'DeekSuck 微信收款二维码' }),
      h('a', { href: path + '/poster', target: '_blank', rel: 'noopener', class: 'button text small' }, '查看完整活动海报')),
    h('form', { class: 'form-stack', onsubmit: async (event) => {
      event.preventDefault();
      submit.disabled = true;
      try {
        await api(path + '/submit', { method: 'POST', body: { transaction_ref: reference.value.trim() } });
        toast('已提交，等待核对入账'); refresh({ quiet: true });
      } catch (error) { toast(error.message, 'error'); }
      finally { submit.disabled = false; }
    } },
    h('p', {}, `${order.name} · ${money(order.amount_fen)} · ${number(order.credits, 0)} 积分`),
    h('div', { class: 'row-actions' }, h('code', {}, order.order_code), copyCode),
    h('p', { class: 'muted' }, canScan
      ? '微信扫码后选择同一档位，把网站订单号写入微信备注。付款后，从微信账单复制交易单号并提交。'
      : '如果此前已完成付款，可提交微信交易单号供管理员核对。'),
    field('微信交易单号', reference), submit));
}

export function rechargePage(ctx) {
  const view = resource(ctx, async () => {
    const [recharge, overview] = await Promise.allSettled([api('/api/recharge', { signal: ctx.signal }),
      api('/api/overview', { signal: ctx.signal })]);
    if (recharge.status === 'rejected') throw recharge.reason;
    return { ...recharge.value, balance: overview.value?.credits?.balance };
  }, (data, refresh) => {
    const current = data.orders.find((order) => order.week_start === data.week_start);
    const cards = data.plans.map((plan) => h('div', { class: 'recharge-plan' },
      h('h3', {}, plan.name), h('div', { class: 'recharge-price' }, money(plan.amount_fen)),
      h('p', {}, `${number(plan.credits, 0)} 积分`),
      h('p', { class: 'muted' }, `${plan.storage_gib} GiB 媒体库 · ${plan.persona_limit === null ? '角色不限' : `${plan.persona_limit} 个角色`}`),
      button(current?.plan === plan.id ? '本周已选择' : '选择此档', {
        disabled: Boolean(current) || !data.enabled, onclick: async (event) => {
          const trigger = event.currentTarget;
          if (!await confirm('确认充值档位', `选择 ${plan.name}，应付 ${money(plan.amount_fen)}。每个账号每自然周只可创建一单。`, '创建订单')) return;
          trigger.disabled = true;
          try { await api('/api/recharge/orders', { method: 'POST', body: { plan: plan.id } }); refresh({ quiet: true }); }
          catch (error) { toast(error.message, 'error'); }
          finally { trigger.disabled = false; }
        },
      })));
    return h('div', { class: 'recharge-page' },
      data.balance !== undefined && h('div', { class: 'metric-grid' }, metric('当前余额', number(data.balance), 'Credits')),
      panel('微信充值活动', h('div', { class: 'panel-pad' },
        h('p', { class: 'muted' }, '每个账号每自然周限一单。按北京时间周一 00:00 重置，付款流水核对后积分入账。'),
        h('p', { class: 'muted' }, `当前档位 ${data.tier_label || '免费'}，权益按历史已入账的最高档位计算。`),
        h('div', { class: 'recharge-plans' }, cards))),
      current?.status === 'pending' && panel('本周订单', payOrder(current, data.enabled, refresh)),
      panel('充值记录', table([
        { label: '订单', render: orderLabel }, { label: '金额', render: (row) => money(row.amount_fen) },
        { label: '积分', render: (row) => number(row.credits, 0) },
        { label: '状态', render: (row) => stateNames[row.status] || row.status },
        { label: '创建时间', render: (row) => date(row.created_at) },
        { label: '操作', render: (row) => row.status === 'pending' && row.id !== current?.id ? button('补交已付流水', {
          onclick: () => dialog('补交付款流水', h('div', { class: 'dialog-body' }, payOrder(row, false, refresh))),
        }) : '—' },
      ], data.orders, { empty: '暂无充值记录' })));
  });
  return h('div', {}, pageHeader('充值', null, iconButton('refresh', '刷新充值状态', { onclick: () => view.refresh() })), view.root);
}

function reviewOrder(order, refresh) {
  const paymentDate = input({ type: 'date', value: order.payment_date || '', required: true });
  const amount = input({ type: 'text', inputmode: 'decimal', pattern: '[0-9]+([.][0-9]{1,2})?', required: true });
  const verified = input({ type: 'checkbox', required: true });
  const submit = button('确认入账', { type: 'submit', kind: 'primary' });
  const sheet = dialog('核对微信到账', h('form', { class: 'dialog-body form-stack', onsubmit: async (event) => {
    event.preventDefault();
    submit.disabled = true;
    try {
      const amountFen = Math.round(Number(amount.value) * 100);
      await api(`/api/admin/recharge/${encodeURIComponent(order.id)}/review`, { method: 'POST', body: {
        action: 'approve', payment_date: paymentDate.value, amount_fen: amountFen, transaction_ref: order.transaction_ref,
        verified: verified.checked,
      } });
      toast('积分已入账'); sheet.close(); refresh({ quiet: true });
    } catch (error) { toast(error.message, 'error'); }
    finally { submit.disabled = false; }
  } }, orderLabel(order), h('p', {}, `订单金额 ${money(order.amount_fen)} · ${number(order.credits, 0)} 积分`),
  h('p', { class: 'mono' }, order.transaction_ref),
  field('微信到账金额（元）', amount), field('微信付款日期（北京时间）', paymentDate),
  h('label', { class: 'row-actions' }, verified, '我已在微信账单核对交易单号、金额和日期'),
  h('div', { class: 'dialog-actions' }, submit)));
}

export function rechargeAdminPage(ctx) {
  const view = resource(ctx, () => api('/api/admin/recharge', { signal: ctx.signal }), (data, refresh) =>
    panel('微信充值审核', table([
      { label: '订单', render: orderLabel }, { label: '成员 ID', key: 'user_id' },
      { label: '金额 / 积分', render: (row) => `${money(row.amount_fen)} / ${number(row.credits, 0)}` },
      { label: '交易单号', render: (row) => row.transaction_ref ? h('code', {}, row.transaction_ref) : '—' },
      { label: '状态', render: (row) => stateNames[row.status] || row.status },
      { label: '操作', render: (row) => h('div', { class: 'row-actions' },
        ['submitted', 'settling'].includes(row.status) && button(row.status === 'settling' ? '重新核对' : '核对到账', { onclick: () => reviewOrder(row, refresh) }),
        row.status === 'submitted' && button('退回', { onclick: async () => {
          if (!await confirm('退回付款流水', '订单将退回待付款状态，成员可更正并重新提交流水。', '退回')) return;
          try { await api(`/api/admin/recharge/${encodeURIComponent(row.id)}/review`, { method: 'POST', body: { action: 'return' } }); refresh({ quiet: true }); }
          catch (error) { toast(error.message, 'error'); }
        } })) },
    ], data.items, { empty: '暂无充值订单' })));
  return h('div', {}, pageHeader('充值审核', null, iconButton('refresh', '刷新审核列表', { onclick: () => view.refresh() })), view.root);
}
