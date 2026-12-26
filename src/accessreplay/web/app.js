import { activity, distribution } from './charts.js';
import { policyPage } from './policies.js';
import {
  $,
  actions,
  api,
  button,
  chip,
  dialog,
  display,
  div,
  el,
  empty,
  facts,
  field,
  format,
  icon,
  input,
  notify,
  padded,
  pretty,
  reasons,
  roles,
  select,
  statuses,
  table,
  tag,
  text,
  title,
} from './ui.js';

const pages = {
  overview: ['Обзор доступа', 'Заявки, временные права и решения за последние 24 часа', overview],
  requests: ['Заявки', 'Откройте заявку, чтобы посмотреть согласования или отозвать права.', requests],
  people: ['Сотрудники', 'Группы, допуск и роли в рабочей области', people],
  replay: ['Проверка доступа', 'Узнайте, что разрешено сейчас или было разрешено в прошлом.', replay],
  policies: ['Политики', 'Сравните новую политику с действующей до публикации.', policies],
  events: ['Журнал аудита', 'События рабочей области в обратном порядке', events],
};
const kinds = {
  initialize: 'Создание области',
  request: 'Заявка',
  review: 'Согласование',
  revoke: 'Отзыв',
  propose: 'Предложение',
  publish: 'Решение по политике',
  suspend: 'Статус сотрудника',
  check: 'Проверка',
};
const hues = ['amber', 'blue', 'mint', 'rose'];
const label = (p) => p.roles.map((r) => roles[r]).join(' · ') || 'Сотрудник';
const count = (status) => ws.tickets.filter((t) => t.status === status).length;
const person = (id) => ws.directory.find((p) => p.id === id) || { id, name: id, roles: [] };
const resource = (id) => ws.resources.find((r) => r.id === id);
const can = (role) => ws.actor.roles.includes(role);
let ws;
let generation = 0;
let tab = 'all';

function profile(p, sub = label(p)) {
  const hue = hues[Array.from(p.id).reduce((s, c) => s + c.charCodeAt(0), 0) % 4];
  const initials = p.name
    .split(' ')
    .slice(0, 2)
    .map((word) => word[0])
    .join('');
  return div(
    'row-user',
    el('span', `avatar ${hue}`, initials),
    div('profile', el('strong', '', p.name), sub ? el('small', '', sub) : null),
  );
}

async function switchActor() {
  const directory = await api('demo/actors');
  const buttons = directory.people.map((p) => {
    const disabled = directory.suspended.includes(p.id);
    const row = button(
      profile(p),
      async () => {
        sessionStorage.setItem('demo-actor', p.id);
        $('dialog').close();
        await load();
      },
      'choice split',
    );
    if (disabled) row.append(chip('Отключён'));
    else if (p.id === ws?.actor.id) row.append(icon('check'));
    row.disabled = disabled;
    return row;
  });
  dialog('Сменить участника', text('Доступно только в локальной демонстрации.'), ...buttons);
}

function guide() {
  dialog(
    'Как проверить выдачу прав',
    text(
      '1. Откройте «Заявки». Найдите заявку Нины Лариной на развёртывание платёжного сервиса. Тимур уже подтвердил её.',
    ),
    text(
      '2. Нажмите на имя в правом верхнем углу и выберите Миру Белову. Откройте заявку Нины, укажите причину и подтвердите её.',
    ),
    text(
      '3. На странице «Проверка доступа» выберите Нину, платёжный сервис и развёртывание. Сравните решение сейчас и за минуту до подтверждения.',
    ),
    text(
      '4. Откройте «Политики», загрузите пример ограничения и сравните его с журналом. Расчёт не меняет права.',
    ),
    button(
      'Открыть заявки',
      () => {
        $('dialog').close();
        location.hash = 'requests';
      },
      'action',
    ),
  );
}

async function load() {
  const current = ++generation;
  const route = location.hash.slice(1);
  const name = Object.hasOwn(pages, route) ? route : 'overview';
  const [heading, subtitle, render] = pages[name];
  $('problem').hidden = true;
  $('view').setAttribute('aria-busy', 'true');
  $('new').disabled = true;
  try {
    const data = await api('workspace');
    if (current !== generation) return;
    ws = data;
    $('db-status').classList.add('ready');
    $('db-status').textContent = 'PostgreSQL подключён';
    $('company').textContent = ws.name;
    $('person').replaceChildren(
      profile(ws.actor, roles[ws.actor.roles.find((r) => r !== 'auditor')] || 'Сотрудник'),
      icon('down'),
    );
    $('pending').textContent = count('pending');
    $('title').textContent = heading;
    $('subtitle').textContent = subtitle;
    for (const link of document.querySelectorAll('nav a')) {
      if (link.hash === '#' + name) {
        link.setAttribute('aria-current', 'page');
        $('page-name').textContent = Array.from(link.childNodes)
          .filter((node) => node.nodeType === Node.TEXT_NODE)
          .map((node) => node.textContent.trim())
          .join('');
      } else link.removeAttribute('aria-current');
    }
    document.title = `${heading} · AccessReplay`;
    const content = await render();
    if (current === generation) $('view').replaceChildren(content);
  } catch (error) {
    if (current !== generation) return;
    $('view').replaceChildren();
    $('db-status').classList.remove('ready');
    $('db-status').textContent = 'Данные недоступны';
    $('person').replaceChildren('Сменить участника', icon('down'));
    ws = null;
    display(error);
  } finally {
    if (current === generation) {
      $('view').removeAttribute('aria-busy');
      $('new').disabled = !ws;
    }
  }
}

function metric(name, value, detail, hue, symbol, page, filter = 'all') {
  const node = el(
    'a',
    `box metric ${hue}`,
    div('metric-top', name, icon(symbol)),
    el('b', '', value),
    el('small', '', ...detail),
  );
  node.href = '#' + page;
  node.onclick = () => {
    tab = filter;
  };
  return node;
}

async function overview() {
  if (!can('auditor'))
    return div(
      'stack',
      div('callout', 'У вас нет роли аудитора. В обзоре видны только доступные вам заявки.'),
      requests(),
    );
  const { chart, total, denied } = activity(await api('activity'), ws.at);
  const waiting = ws.tickets.filter((t) => t.status === 'pending');
  const dual = waiting.filter((t) => t.lanes.length === 2).length;
  const metrics = div(
    'cards',
    metric(
      'Ожидают решения',
      waiting.length,
      [el('em', '', dual), ' с двойной проверкой'],
      'amber',
      'inbox',
      'requests',
      'pending',
    ),
    metric(
      'Временные права',
      count('active'),
      ['Действуют сейчас'],
      'mint',
      'key',
      'requests',
      'active',
    ),
    metric(
      'Сотрудники',
      ws.directory.length,
      [el('em', '', ws.resources.length), ' ресурсов в области'],
      'blue',
      'users',
      'people',
    ),
    metric(
      'Проверки доступа',
      total,
      ['Отказано: ', el('em', '', denied), ' за 24 часа'],
      'rose',
      'pulse',
      'events',
    ),
  );
  const more = el('a', 'link', 'Все заявки', icon('right'));
  more.href = '#requests';
  more.onclick = () => {
    tab = 'all';
  };
  return div(
    '',
    metrics,
    div('panels', chart, distribution(ws)),
    div('box', div('box-head split', title('Последние заявки'), more), tickets(ws.tickets.slice(0, 5))),
  );
}

function tickets(items) {
  if (!items.length) return empty('В этом списке пока нет заявок.');
  const rows = items.map((t) => {
    const target = resource(t.target.resource);
    return [
      [
        el('span', 'mono', `#${t.id}`),
        profile(person(t.target.subject), null),
        div('', target.name, el('small', '', target.environment.toUpperCase())),
        el('span', 'action-label', actions[t.target.action]),
        `${t.minutes} мин`,
        `${t.approvals.length} из ${t.lanes.length}`,
        tag(t.status),
        icon('next'),
      ],
      () => ticket(t),
    ];
  });
  return table(['№', 'Сотрудник', 'Ресурс', 'Действие', 'Срок', 'Подтверждения', 'Статус', ''], rows, [
    'minor',
    '',
    '',
    'optional',
    'minor',
    'minor',
    '',
    'optional',
  ]);
}

function requests() {
  const box = div('box');
  function update() {
    const filters = { all: 'Все', pending: 'На проверке', active: 'Действующие', closed: 'Закрытые' };
    const selectTab = Object.entries(filters).map(([key, name]) => {
      const item = button(
        name,
        () => {
          tab = key;
          update();
        },
        '',
      );
      item.setAttribute('aria-pressed', String(tab === key));
      return item;
    });
    const rows = ws.tickets.filter(
      (t) =>
        tab === 'all' ||
        t.status === tab ||
        (tab === 'closed' && !['active', 'pending'].includes(t.status)),
    );
    box.replaceChildren(div('tabbar', ...selectTab), tickets(rows));
  }
  update();
  return box;
}

function rationale() {
  const reason = el('textarea');
  reason.placeholder = 'Укажите причину, не менее 8 символов';
  reason.maxLength = 500;
  return reason;
}

async function submit(command, message) {
  if (command.reason?.trim().length < 8) throw new Error('Напишите причину: от 8 до 500 символов.');
  const result = await api('commands', command, crypto.randomUUID());
  $('dialog').close();
  await load();
  notify(`${message} · событие #${result.seq}`);
}

function ticket(t) {
  const own = t.target.subject === ws.actor.id;
  const nodes = [
    div('split', profile(person(t.target.subject)), tag(t.status)),
    facts({
      Ресурс: resource(t.target.resource).name,
      Операция: actions[t.target.action],
      Срок: `${t.minutes} мин`,
      [t.expires ? 'Действует до' : 'Согласовать до']: format(t.expires || t.deadline),
    }),
    div('callout', t.reason),
    el('h3', '', 'Согласования'),
  ];
  for (const lane of t.lanes) {
    const vote = t.approvals.find((a) => a.lane === lane);
    nodes.push(
      div(
        'approval-row split',
        div('', roles[lane], vote ? text(`${person(vote.actor).name} · ${vote.reason}`) : null),
        vote ? chip(format(vote.at)) : chip(t.status === 'pending' ? 'Ожидание' : 'Нет решения'),
      ),
    );
  }
  const available = t.lanes.filter((lane) => can(lane) && !t.approvals.some((a) => a.lane === lane));
  const review =
    t.status === 'pending' &&
    !own &&
    available.length &&
    !t.approvals.some((a) => a.actor === ws.actor.id);
  const revoke = ['active', 'pending'].includes(t.status) && (own || can('security'));
  const note = rationale();
  const lane = select(available.map((k) => [k, roles[k]]));
  if (review && available.length > 1) nodes.push(field('Роль согласующего', lane));
  if (review || revoke) nodes.push(field('Комментарий к решению', note));
  const row = div('buttons');
  const base = { ticket: t.id, expected: t.updated };
  function decide(approve) {
    return submit(
      { ...base, kind: 'review', lane: lane.value, approve, reason: note.value },
      approve ? 'Подтверждение записано' : 'Заявка отклонена',
    );
  }
  if (review)
    row.append(
      button('Подтвердить', () => decide(true), 'action', 'check'),
      button('Отклонить', () => decide(false), 'secondary danger'),
    );
  if (revoke)
    row.append(
      button(
        t.status === 'pending' ? 'Отозвать заявку' : 'Отозвать доступ',
        () => submit({ ...base, kind: 'revoke', reason: note.value }, 'Отзыв зарегистрирован'),
        'secondary danger',
      ),
    );
  if (row.childElementCount) nodes.push(row);
  if (!review && t.status === 'pending')
    nodes.push(text('Для согласования выберите другого участника с подходящей ролью.'));
  dialog(`Заявка #${t.id}`, ...nodes);
}

function targets(initial) {
  const resources = select(
    ws.resources.map((r) => [r.id, `${r.name} · ${r.environment}`]),
    initial?.resource,
  );
  const action = select([]);
  function update() {
    action.replaceChildren(...resource(resources.value).actions.map((a) => new Option(actions[a], a)));
  }
  update();
  if (initial?.action) action.value = initial.action;
  resources.addEventListener('change', update);
  return {
    resources,
    action,
    fields: div('fields', field('Ресурс', resources), field('Действие', action)),
    target: (subject) => ({ subject, resource: resources.value, action: action.value }),
  };
}

function ask() {
  const picker = targets({ resource: 'logs', action: 'export' });
  const note = rationale();
  const minutes = input('number', 30);
  minutes.min = '1';
  const hint = div('callout');
  const send = button(
    'Отправить заявку',
    () =>
      submit(
        {
          kind: 'request',
          resource: picker.resources.value,
          action: picker.action.value,
          minutes: Number(minutes.value),
          reason: note.value,
        },
        'Заявка отправлена',
      ),
    'action',
    'right',
  );
  let request = 0;
  async function update() {
    const version = ++request;
    send.disabled = true;
    const { decision } = await api('explain', picker.target(ws.actor.id));
    if (version !== request) return;
    hint.textContent = reasons[decision.reason];
    if (decision.effect === 'approval') {
      minutes.max = decision.terms.max_minutes;
      minutes.value = Math.min(decision.terms.max_minutes, Number(minutes.value));
      hint.textContent += ` До ${minutes.max} мин. ${decision.terms.security_review ? 'Нужны два согласования.' : 'Достаточно одного согласования.'}`;
      send.disabled = false;
    }
  }
  picker.fields.onchange = () => update().catch(display);
  dialog(
    'Новая заявка',
    profile(ws.actor),
    picker.fields,
    hint,
    field('Срок в минутах', minutes),
    field('Обоснование', note),
    send,
  );
  update().catch(display);
}

function people() {
  function edit(p, disabled) {
    const note = rationale();
    dialog(
      disabled ? 'Восстановить доступ' : 'Приостановить доступ',
      profile(p),
      div(
        'callout',
        disabled
          ? 'Старые временные права останутся закрыты.'
          : 'Будут аннулированы активные права и открытые заявки, в которых этот сотрудник участвовал как заявитель или согласующий.',
      ),
      field('Причина', note),
      button(
        disabled ? 'Восстановить' : 'Приостановить',
        () =>
          submit(
            { kind: 'suspend', person: p.id, disabled: !disabled, reason: note.value },
            'Статус изменён',
          ),
        'action',
      ),
    );
  }
  const rows = ws.directory.map((p) => {
    const disabled = ws.suspended.includes(p.id);
    return [
      [
        profile(p),
        p.groups.join(', '),
        p.clearance,
        el('span', `status ${disabled ? 'rose' : 'mint'}`, disabled ? 'Отключён' : 'Активен'),
        can('security') && p.id !== ws.actor.id
          ? button('Изменить', () => edit(p, disabled), 'link')
          : null,
      ],
    ];
  });
  return div(
    'box',
    table(['Участник', 'Группы', 'Допуск', 'Статус', ''], rows, ['', 'optional', 'minor', '', '']),
  );
}

function replay() {
  const audit = can('auditor');
  const who = select(
    (audit ? ws.directory : [ws.actor]).map((p) => [p.id, p.name]),
    ws.actor.id,
  );
  const picker = targets({ resource: 'billing', action: 'deploy' });
  const time = input('datetime-local');
  time.step = '1';
  const result = div('box padded decision stack');
  let version = 0;
  async function run(record) {
    const current = ++version;
    const target = picker.target(who.value);
    const query = time.value ? '?at=' + encodeURIComponent(new Date(time.value).toISOString()) : '';
    $('problem').hidden = true;
    if (record && query) throw new Error('В журнал можно записать только текущую проверку.');
    const response = record
      ? await api('commands', { kind: 'check', target }, crypto.randomUUID())
      : await api('explain' + query, target);
    if (current !== version) return;
    const d = response.decision || response;
    const factsMap = {
      'Время решения': format(response.at),
      Событие: `#${response.seq}`,
      Правила: d.matched.join(', ') || 'Нет совпадений',
      Основание: d.grant ? `Заявка #${d.grant}` : 'Политика',
    };
    if (d.terms) {
      factsMap['Лимит'] = `${d.terms.max_minutes} мин`;
      factsMap['Согласования'] = d.terms.security_review ? 'Два' : 'Одно';
    }
    result.replaceChildren(
      div('split', title('Решение'), tag(d.effect)),
      text(
        `${person(target.subject).name} · ${resource(target.resource).name} · ${actions[target.action]}`,
      ),
      div('callout', reasons[d.reason]),
      facts(factsMap),
      text(
        record
          ? 'Записано в журнал аудита.'
          : `Версия политики ${response.revision}. Проверка без записи в журнал.`,
      ),
    );
  }
  const save = button('Записать в журнал', () => run(true));
  const form = padded(
    title('Параметры проверки'),
    field('Сотрудник', who),
    picker.fields,
    audit ? field('Дата и время на этом компьютере', time) : null,
    audit ? text('Оставьте время пустым для проверки на текущий момент.') : null,
    div(
      'buttons',
      button('Проверить', () => run(false), 'action', 'search'),
      save,
    ),
  );
  form.oninput = () => {
    version++;
    save.disabled = Boolean(time.value);
    result.replaceChildren(empty('Параметры изменились. Запустите проверку.'));
  };
  run(false).catch(display);
  return div('form-grid', form, result);
}

function policies() {
  if (!ws.policy)
    return padded(
      text('Для просмотра политик выберите аудитора, автора политик или службу безопасности.'),
    );
  return policyPage(ws, submit, person);
}

function describe(e) {
  const cmd = e.command;
  if (cmd.kind === 'check')
    return `${resource(cmd.target.resource)?.name || cmd.target.resource} · ${actions[cmd.target.action]}`;
  if (cmd.kind === 'suspend') return person(cmd.person).name;
  if (cmd.kind === 'initialize') return cmd.definition.name;
  return `#${e.receipt.ticket || e.receipt.proposal} · ${cmd.reason.slice(0, 48)}`;
}

async function events() {
  if (!can('auditor')) return padded(text('Для просмотра журнала нужна роль аудитора.'));
  const body = div('');
  const selector = select([['', 'Все события'], ...Object.entries(kinds)]);
  selector.setAttribute('aria-label', 'Тип события');
  const entries = [];
  let part = 0;
  async function fetchPage(before) {
    const version = ++part;
    const page = await api(
      `history?kind=${selector.value}&limit=30${before ? '&before=' + before : ''}`,
    );
    if (version !== part) return;
    if (!before) entries.length = 0;
    entries.push(...page.rows);
    const rows = entries.map((e) => [
      [
        el('span', 'mono', `#${e.seq}`),
        format(e.at),
        person(e.actor).name,
        kinds[e.command.kind],
        describe(e),
        e.receipt.effect
          ? tag(e.receipt.effect)
          : e.receipt.status
            ? tag(e.receipt.status)
            : chip('Записано'),
        icon('next'),
      ],
      () => {
        dialog(
          `Событие #${e.seq}`,
          text(`${format(e.at)} · ${person(e.actor).name}`),
          el('pre', '', pretty(e)),
        );
      },
    ]);
    body.replaceChildren(
      rows.length
        ? table(['№', 'Время', 'Участник', 'Событие', 'Объект', 'Итог', ''], rows, [
            'minor',
            'optional',
            '',
            '',
            'minor',
            '',
            'optional',
          ])
        : empty('Таких событий ещё нет.'),
    );
    if (page.before)
      body.append(button('Загрузить ещё', () => fetchPage(page.before), 'link more', 'down'));
  }
  selector.onchange = () => fetchPage().catch(display);
  const verify = button(
    'Проверить целостность',
    async () => {
      const report = await api('integrity');
      dialog(
        'Журнал проверен',
        div('callout', `Восстановлено событий: ${report.head}. Состояние и контрольные точки совпали.`),
        text('SHA-256 последнего события'),
        el('pre', '', report.digest),
      );
    },
    'secondary',
    'verified',
  );
  await fetchPage();
  return div('box', div('box-head split', selector, verify), body);
}

$('refresh').onclick = load;
$('close').onclick = () => $('dialog').close();
$('person').onclick = () => switchActor().catch(display);
$('guide').onclick = guide;
$('new').onclick = ask;
window.addEventListener('hashchange', () => {
  $('dialog').close();
  window.scrollTo(0, 0);
  load();
});
load();
