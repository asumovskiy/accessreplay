import { chip, div, effects, el, icon, svgNode, title } from './ui.js';

const colors = { allow: 'mint', approval: 'amber', deny: 'rose' };

function caption(x, y, content, extra = {}) {
  const text = svgNode('text', { x, y, ...extra });
  text.textContent = content;
  return text;
}

export function activity(stats, at) {
  const stamp = new Date(at);
  stamp.setUTCMinutes(0, 0, 0);
  const points = Array.from({ length: 24 }, (_, i) => ({
    hour: new Date(stamp.getTime() - (23 - i) * 3600000),
    allow: 0,
    approval: 0,
    deny: 0,
  }));
  for (const row of stats.rows) {
    const point = points.find((p) => p.hour.getTime() === Date.parse(row.hour));
    if (point) point[row.effect] += row.n;
  }
  const counts = Object.keys(colors).map((k) => [k, points.reduce((n, p) => n + p[k], 0)]);
  const total = counts.reduce((sum, [, n]) => sum + n, 0);
  const top = Math.max(
    4,
    Math.ceil(Math.max(...points.map((p) => p.allow + p.approval + p.deny)) / 4) * 4,
  );
  const area = div('plot-area');
  const graph = svgNode('svg', {
    class: 'plot',
    viewBox: '0 0 590 186',
    role: 'img',
    'aria-label': `Проверок за последние 24 часа: ${total}`,
  });
  const tooltip = div('plot-tooltip');
  tooltip.hidden = true;
  area.append(graph, tooltip);
  for (let i = 0; i <= 4; i++) {
    const y = 150 - i * 34;
    graph.append(
      svgNode('path', { d: `M30 ${y}H583`, class: 'grid' }),
      caption(18, y + 4, String((top * i) / 4), { 'text-anchor': 'end' }),
    );
  }
  points.forEach((p, i) => {
    const group = svgNode('g');
    const x = 34 + i * 22.9;
    const time = String(p.hour.getHours()).padStart(2, '0') + ':00';
    if (i % 4 === 0 || i === 23)
      graph.append(
        caption(x + 7, 174, time, {
          'text-anchor': i === 23 ? 'end' : 'middle',
          class: i % 8 && i !== 23 ? 'minor-tick' : '',
        }),
      );
    let y = 150;
    for (const [effect, color] of Object.entries(colors)) {
      const height = (136 * p[effect]) / top;
      if (!height) continue;
      y -= height;
      group.append(
        svgNode('rect', {
          x,
          y,
          width: 14,
          height: Math.max(0.5, height - 1.25),
          class: color,
        }),
      );
    }
    group.append(svgNode('rect', { x, y: 8, width: 16, height: 146, opacity: 0 }));
    group.onmouseenter = () => {
      tooltip.textContent = `${time} · разрешено ${p.allow} · по заявке ${p.approval} · отказ ${p.deny}`;
      tooltip.hidden = false;
    };
    group.onmouseleave = () => {
      tooltip.hidden = true;
    };
    graph.append(group);
  });
  const audit = el('a', 'link', 'Журнал аудита', icon('right'));
  audit.href = '#events';
  const chart = div(
    'box chart',
    div('box-head split', title('Проверки за 24 часа'), audit),
    div(
      'chart-label',
      el('b', '', `Всего ${total}`),
      ...counts.map(([k, n]) => div(`legend ${colors[k]}`, el('span'), effects[k], el('b', '', n))),
    ),
    area,
  );
  if (stats.pending) chart.append(textPending(stats.pending));
  return chart;
}

function textPending(n) {
  return el('p', 'aside-link', `Ожидают подсчёта: ${n}. Обновите данные через секунду.`);
}

export function distribution(ws) {
  const rules = ws.policy.rules;
  const list = el('dl', 'distribution');
  const names = { allow: 'Разрешение', approval: 'Согласование', deny: 'Запрет' };
  for (const [effect, name] of Object.entries(names)) {
    const count = rules.filter((r) => r.effect === effect).length;
    list.append(el('dt', '', name), el('dd', '', count));
  }
  list.append(el('dt', '', 'Всего правил'), el('dd', '', rules.length));
  const policy = el('a', 'link', 'Сравнить права', icon('right'));
  policy.href = '#policies';
  const people = el('a', 'link', `Сотрудники · ${ws.directory.length}`);
  people.href = '#people';
  return div(
    'box summary-box',
    div('box-head split', title('Политика'), chip(`Версия ${ws.revision}`)),
    list,
    div('aside-link split', policy, people),
    el('p', 'resource-count', `Ресурсов в области: ${ws.resources.length}`),
  );
}
