import {api} from './api.js';
import {h} from './ui.js';

const releases = 'https://github.com/Natsummerance/Natsum/releases';
const formats = new Map([
  ['macOS-arm64.dmg', 'macOS'], ['macOS-x64.dmg', 'macOS'], ['Windows-x64-Setup.exe', 'Windows'],
  ['linux-amd64.deb', 'Linux'], ['linux-amd64.tar.gz', 'Linux'],
]);

function variants(assets) {
  const groups = new Map();
  for (const asset of assets) {
    if (!/^\d+\.\d+\.\d+$/.test(asset?.version) || !/^[0-9a-f]{64}$/.test(asset.sha256)) continue;
    const name = asset.name ?? asset.mirror_url?.split('/').pop();
    const prefix = 'Natsum-' + asset.version + '-';
    if (typeof name !== 'string' || !name.startsWith(prefix) || typeof asset.platform !== 'string'
      || formats.get(name.slice(prefix.length)) !== asset.platform
      || asset.mirror_url !== '/downloads/natsum/' + name
      || ![releases, releases + '/download/v' + asset.version + '/' + name].includes(asset.github_url)) continue;
    if (!groups.has(asset.platform)) groups.set(asset.platform, []);
    groups.get(asset.platform).push(asset);
  }
  return groups;
}

export function natsumDownloads(ctx) {
  const link = (label, href, className = '') => h('a', {href, class: className, target: '_blank', rel: 'noopener noreferrer'}, label);
  const content = h('div', {class: 'natsum-download-options'}, link('GitHub 发布页 ↗', releases));
  const card = h('section', {class: 'connection-info natsum-downloads', 'aria-label': 'Natsum 下载'},
    h('div', {class: 'panel-heading'}, h('h2', {}, 'Natsum'), link('查看源码 ↗', 'https://github.com/Natsummerance/Natsum', 'muted')),
    h('p', {class: 'muted'}, '图形化 AI 工作台。登录桌面版中的 DeekSuck 账号后，可通过 Natsum Pocket 接续自己的工作区。'), content,
    h('a',{href:'#natsum-devices'},'查看我的 Natsum 设备 →'));
  api('/api/natsum/downloads', {signal: ctx.signal}).then(data => {
    if (ctx.signal.aborted || !Array.isArray(data.assets)) return;
    const groups = variants(data.assets);
    if (!groups.size) return;
    // 桌面仍是三列，手机仍按系统排列；同一张卡里的安装包分别提供版本、入口和校验和。
    const option = asset => h('div', {role: 'group', 'aria-label': asset.platform + ' · ' + asset.detail},
      h('small', {class: 'muted'}, `${asset.detail} · v${asset.version}`),
      h('div', {class: 'row-actions'}, link('本站镜像', asset.mirror_url), link('GitHub ↗', asset.github_url),
        h('details', {}, h('summary', {}, 'SHA-256'), h('code', {}, asset.sha256))));
    content.replaceChildren(...Array.from(groups, ([platform, rows]) => h('div', {class: 'natsum-download-option'},
      h('div', {class: 'row-actions'}, h('strong', {}, platform),
        platform === 'Linux' && rows.some(row => row.mirror_url.endsWith('.tar.gz'))
          ? h('small', {class: 'muted'}, '需桌面环境、glibc 2.35+ 和 GTK 3') : null),
      ...rows.map(option))));
  }).catch(() => {});
  return card;
}
