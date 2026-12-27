export const $ = (id) => document.getElementById(id);
export const effects = { allow: 'Разрешено', deny: 'Отказ', approval: 'По заявке' };
export const actions = {
  read: 'Чтение',
  write: 'Изменение',
  export: 'Экспорт',
  deploy: 'Развёртывание',
};
export const roles = {
  reviewer: 'Согласующий',
  security: 'Безопасность',
  editor: 'Автор политик',
  auditor: 'Аудитор',
};
export const statuses = {
  pending: 'На проверке',
  active: 'Действует',
  expired: 'Истёк',
  revoked: 'Отозван',
  rejected: 'Отклонена',
  superseded: 'Аннулирован',
  published: 'Опубликована',
  ...effects,
};
export const reasons = {
  unknown_target: 'Объект, операция или сотрудник не найдены.',
  suspended: 'Учётная запись приостановлена.',
  clearance: 'Уровень допуска ниже требуемого для ресурса.',
  default_deny: 'Нет подходящего разрешающего правила.',
  explicit_deny: 'Явный запрет имеет приоритет над разрешениями.',
  standing_access: 'Политика разрешает постоянный доступ.',
  temporary_grant: 'Все согласования получены. Срок доступа ещё не истёк.',
  needs_review: 'Операция требует согласования.',
};
const messages = {
  inactive_principal: 'Участник отключён. Выберите другого.',
  stale_ticket: 'Заявку уже изменили. Обновите данные.',
  not_requestable: 'Для этой операции нельзя запросить временный доступ.',
  already_open: 'По этому доступу уже есть действующая заявка.',
  self_review: 'Собственную заявку согласовать нельзя.',
  repeat_reviewer: 'Нужен второй независимый участник.',
  stale_policy: 'Политика изменилась. Обновите данные и повторите расчёт.',
  no_changes: 'Нет изменений.',
  duration_exceeded: 'Срок превышает разрешённый политикой.',
  unknown_selector: 'Неизвестная группа или ресурс.',
  invalid_time: 'Выберите время в прошлом.',
  before_creation: 'В это время рабочая область ещё не существовала.',
  editor_only: 'Предложить изменение может только автор политик.',
  author_suspended: 'Автор отключён.',
  not_pending: 'Заявка больше не ожидает согласования.',
  security_only: 'Требуется участник службы безопасности.',
  wrong_lane: 'Необходим другой согласующий.',
  auditor_only: 'Для этого раздела нужна роль аудитора.',
  cannot_simulate: 'Для расчёта нужны права аудитора, автора политик или службы безопасности.',
};

export function el(tag, cls, ...parts) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.append(...parts.filter((value) => value !== null && value !== undefined));
  return node;
}

export const div = (cls, ...parts) => el('div', cls, ...parts);
export const text = (value) => el('p', '', value);
export const title = (value) => el('h2', '', value);
export const tag = (value) => el('span', `status ${value}`, statuses[value] || value);
export const padded = (...parts) => div('box padded stack', ...parts);
export const pretty = (data) => JSON.stringify(data, null, 2);
export const format = (date) =>
  new Date(date).toLocaleString('ru-RU', {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
export function field(label, control) {
  control.setAttribute('aria-label', label);
  return el('label', 'field', label, control);
}
export const chip = (value) => el('span', 'chip', value);
export const empty = (value) => el('p', 'empty', value);

export function svgNode(name, attributes = {}) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', name);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}

export function icon(name) {
  const svg = svgNode('svg', { 'aria-hidden': 'true' });
  svg.append(svgNode('use', { href: `/icons.svg#${name}` }));
  return svg;
}

export function button(label, action, cls = 'secondary', symbol) {
  const node = el('button', cls, symbol ? icon(symbol) : null, label);
  node.type = 'button';
  node.onclick = async () => {
    node.disabled = true;
    try {
      await action();
    } catch (error) {
      display(error);
    } finally {
      node.disabled = false;
    }
  };
  return node;
}

export function select(entries, initial) {
  const node = el('select');
  for (const [id, name] of entries) node.add(new Option(name, id));
  if (initial != null && [...node.options].some((o) => o.value === initial)) node.value = initial;
  return node;
}

export function input(type, value = '') {
  const node = el('input');
  node.type = type;
  node.value = value;
  return node;
}

export function facts(entries) {
  const group = div('facts');
  for (const [key, value] of Object.entries(entries)) {
    group.append(div('', el('span', '', key), el('b', '', value)));
  }
  return group;
}

export function table(headers, rows, classes = []) {
  const tr = el('tr');
  headers.forEach((value, i) => {
    const heading = el('th', classes[i], value);
    if (!value) heading.append(el('span', 'sr-only', 'Подробности'));
    tr.append(heading);
  });
  const body = el('tbody');
  for (const [cells, open] of rows) {
    const row = el('tr', open ? 'interactive' : '');
    cells.forEach((item, i) => row.append(el('td', classes[i], item)));
    if (open) {
      row.tabIndex = 0;
      row.onclick = () => Promise.resolve(open()).catch(display);
      row.onkeydown = (e) => {
        if (e.key === 'Enter') row.click();
      };
    }
    body.append(row);
  }
  return div('scroll', el('table', '', el('thead', '', tr), body));
}

export function display(error) {
  const box = $($('dialog').open ? 'dialog-error' : 'problem');
  box.hidden = !error;
  if (!error) return;
  box.textContent =
    error instanceof TypeError ? 'Нет соединения с сервисом. Обновите данные.' : error.message;
  if ($('dialog').open) box.scrollIntoView({ block: 'nearest' });
}

let timer;
export function notify(message) {
  clearTimeout(timer);
  $('toast').textContent = message;
  $('toast').hidden = false;
  timer = setTimeout(() => {
    $('toast').hidden = true;
  }, 3600);
}

export function dialog(name, ...parts) {
  $('dialog-title').textContent = name;
  $('dialog-content').replaceChildren(div('stack', ...parts));
  $('dialog-error').hidden = true;
  if (!$('dialog').open) $('dialog').showModal();
  $('dialog').scrollTop = 0;
}

export async function api(path, data, key) {
  const headers = { 'X-Demo-Actor': sessionStorage.getItem('demo-actor') || 'nina' };
  const options = { headers };
  if (data !== undefined) {
    options.method = 'POST';
    options.body = JSON.stringify(data);
    headers['Content-Type'] = 'application/json';
    if (key) headers['Idempotency-Key'] = key;
  }
  const response = await fetch(`/api/${path}`, options);
  const result = await response.json();
  if (!response.ok) {
    const code = result.error;
    const detail = Array.isArray(result.detail) ? result.detail[0] : null;
    throw new Error(
      messages[code] ||
        code ||
        (detail ? `${detail.loc.join('.')}: ${detail.msg}` : `Ошибка ${response.status}`),
    );
  }
  return result;
}
