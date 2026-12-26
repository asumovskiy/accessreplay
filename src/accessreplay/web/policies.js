import {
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
  icon,
  padded,
  pretty,
  table,
  tag,
  text,
  title,
} from './ui.js';

function readPolicy(editor) {
  try {
    const result = JSON.parse(editor.value);
    if (!Array.isArray(result?.rules)) throw new Error();
    return result;
  } catch {
    throw new Error('Ожидается JSON с массивом rules. Проверьте скобки и запятые.');
  }
}

function reason() {
  const area = el('textarea');
  area.placeholder = 'Не менее 8 символов';
  area.maxLength = 500;
  return area;
}

function outcome(value) {
  if (typeof value === 'string') return tag(value);
  const label = value.terms
    ? `${value.terms.max_minutes} мин · ${value.terms.security_review ? 2 : 1} согл.`
    : null;
  return div('', tag(value.effect), label ? el('small', '', label) : null);
}

function report(data, history, ws, person) {
  const rows = data.rows.map((r) => [
    [
      div(
        '',
        person(r.target.subject).name,
        el(
          'small',
          '',
          `${r.seq ? '#' + r.seq + ' · ' : ''}${ws.resources.find((item) => item.id === r.target.resource)?.name || r.target.resource} · ${actions[r.target.action]}`,
        ),
      ),
      outcome(r.before),
      outcome(r.after),
    ],
  ]);
  const view = div(
    'box',
    div(
      'padded stack',
      div('split', title(history ? 'Повтор проверок' : 'Изменения прав'), chip(`#${data.head}`)),
      facts({
        Проверено: data.checked,
        Изменений: data.changed,
        'Получат доступ': data.added,
        'Потеряют доступ': data.removed,
      }),
      text(
        history
          ? 'Воспроизведены записанные проверки. Сохранены выдачи с совпадающими условиями.'
          : 'Проверены все сотрудники и операции. Публикация закроет временные права и открытые заявки.',
      ),
    ),
    rows.length
      ? table(['Сотрудник и операция', 'Было', 'Станет'], rows)
      : empty('Различий в решениях нет.'),
  );
  if (data.truncated) view.append(empty(`Показаны первые ${rows.length} изменений.`));
  return view;
}

export function policyPage(ws, submit, person) {
  const editor = el('textarea', 'code');
  editor.spellcheck = false;
  editor.value = pretty(ws.policy);
  const result = div('');
  const can = (role) => ws.actor.roles.includes(role);
  let version = 0;
  function reset() {
    version++;
    result.replaceChildren(
      padded(
        title('Оценка изменений'),
        text(
          '«Сравнить права» проверит текущие права для каждой операции. «Повторить журнал» покажет, как изменились бы решения по прошлым проверкам.',
        ),
        div(
          'callout',
          'Для примера запретите экспорт из заказов. Доступ изменится только после независимого подтверждения.',
        ),
      ),
    );
  }
  function set(value) {
    editor.value = pretty(value);
    reset();
  }
  function sample() {
    const deny = {
      id: 'limit_order_export',
      resources: ['orders'],
      actions: ['export'],
      effect: 'deny',
    };
    set({ rules: [deny, ...ws.policy.rules.filter((r) => r.id !== deny.id)] });
  }
  async function compare(history) {
    const run = ++version;
    display(null);
    const data = await api('simulate?history=' + history, readPolicy(editor));
    if (run === version) result.replaceChildren(report(data, history, ws, person));
  }
  function propose() {
    const policy = readPolicy(editor);
    const note = reason();
    dialog(
      'Предложить политику',
      text(
        `Основана на версии ${ws.revision}. Решение принимает другой участник с ролью «Безопасность».`,
      ),
      field('Причина изменения', note),
      button(
        'На согласование',
        () =>
          submit(
            { kind: 'propose', base: ws.revision, policy, reason: note.value },
            'Предложение создано',
          ),
        'action',
      ),
    );
  }
  function review(p) {
    const note = reason();
    const decide = (approve) =>
      submit(
        { kind: 'publish', proposal: p.id, approve, reason: note.value },
        approve ? 'Политика опубликована' : 'Предложение отклонено',
      );
    const current = !p.result && p.base === ws.revision;
    const buttons = div(
      'buttons',
      button('Загрузить в редактор', () => {
        document.getElementById('dialog').close();
        set(p.policy);
        editor.focus();
      }),
    );
    if (current && can('security') && p.author !== ws.actor.id) {
      buttons.append(
        button('Опубликовать', () => decide(true), 'action'),
        button('Отклонить', () => decide(false), 'secondary danger'),
      );
    }
    dialog(
      `Предложение #${p.id}`,
      text(`${person(p.author).name} · ${p.reason}`),
      el('pre', '', pretty(p.policy)),
      current
        ? div(
            'callout danger',
            'При публикации все действующие временные права и открытые заявки будут аннулированы.',
          )
        : null,
      buttons.children.length > 1 ? field('Комментарий к решению', note) : null,
      buttons,
    );
  }
  const list = ws.proposals
    .slice()
    .reverse()
    .map((p) => [
      [
        `#${p.id}`,
        person(p.author).name,
        `v${p.base}`,
        p.result ? tag(p.result) : p.base === ws.revision ? tag('pending') : chip('Устарело'),
        icon('next'),
      ],
      () => review(p),
    ]);
  const controls = div(
    'buttons',
    button('Сравнить права', () => compare(false), 'action', 'branch'),
  );
  if (can('auditor')) controls.append(button('Повторить журнал', () => compare(true)));
  if (can('editor')) controls.append(button('Предложить', propose));
  editor.oninput = reset;
  reset();
  return div(
    'stack',
    div(
      'form-grid',
      padded(
        div('split', title('Редактор правил'), chip(`Версия ${ws.revision}`)),
        div(
          'buttons',
          button('Пример ограничения', sample),
          button('Вернуть текущую', () => set(ws.policy)),
        ),
        field('Политика в формате JSON', editor),
        controls,
      ),
      result,
    ),
    div(
      'box',
      div('box-head split', title('Предложения'), chip(list.length)),
      list.length
        ? table(['№', 'Автор', 'Основа', 'Статус', ''], list, ['', '', 'minor', '', 'optional'])
        : empty('Нет предложений. Автор политик может отправить изменение на согласование.'),
    ),
  );
}
