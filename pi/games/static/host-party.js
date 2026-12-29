// Spielbildschirm: Partyspiele (nach common.js, vor host.js geladen).
'use strict';

// --- Wer wuerde eher ...? ------------------------------------------------------------------------------

function renderWwe(g) {
  if (g.phase === 'final') {
    renderFinal(g.ranking, g.most_named && g.most_named.length
      ? `Am häufigsten genannt: ${g.most_named.join(', ')} (${g.most_votes}×)` : `${g.total} Fragen`);
    return;
  }
  const q = `<div class="wwe-q"><small>Wer würde eher …</small>${esc(wweText(g.question))}</div>`;
  const top = `<div class="host-top"><h1>🤔 Wer würde eher …?</h1><span class="muted">Frage ${g.index}/${g.total}</span>
    <div class="spacer"></div>${g.phase === 'question' ? `<span class="answered">${g.answered}/${g.expected} abgestimmt</span><div class="timer" id="timer">–</div>` : ''}</div>`;
  if (g.phase === 'question') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    revealDeadline = 0;
    const tiles = g.players.map((p) => `<span class="wwe-tile ${p.voted ? 'ok' : ''} ${p.connected ? '' : 'off'}">${esc(p.name)}${p.voted ? ' ✓' : ''}</span>`).join('');
    $('game-view').innerHTML = `${top}<div class="tbar"><div id="tbar-fill"></div></div>
      <div class="wwe-main">${q}<div class="muted">📱 Am Handy für einen Mitspieler stimmen</div><div class="wwe-tiles">${tiles}</div></div>
      <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>
        <button class="secondary" onclick="send({action:'game',cmd:'next'})">Auflösen</button></div>`;
    tickTimer();
    return;
  }
  revealDeadline = Date.now() + (g.next_ms || 0);
  const rows = g.result.rows.filter((r) => r.votes > 0);
  const max = Math.max(1, ...rows.map((r) => r.votes));
  const bars = rows.map((r) => `<li class="${g.result.top.includes(r.name) ? 'top' : ''}"><span class="wn">${esc(r.name)}</span>
      <span class="wbar"><i style="width:${(r.votes / max) * 100}%"></i></span><b>${r.votes}</b></li>`).join('');
  const head = g.result.top.length ? `👉 ${esc(g.result.top.join(' & '))}` : 'Keine Stimmen';
  $('game-view').innerHTML = `${top}<div></div>
    <div class="wwe-main">${q}<div class="big-line">${head}</div><ul class="wwe-bars">${bars}</ul>
      <div class="muted">Wer mit der Mehrheit gestimmt hat: +100</div></div>
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>
      <button id="next-btn" onclick="send({action:'game',cmd:'next'})">${g.index < g.total ? 'Nächste Frage' : 'Endstand'}</button></div>`;
  tickTimer();
}

// --- Reaktions-Buzzer --------------------------------------------------------------------------------
function renderBuzzer(g) {
  if (g.phase === 'final') {
    renderFinal(g.ranking, g.best ? `Schnellste Reaktion: ${g.best.name} (${g.best.ms} ms)` : `${g.rounds} Runden`);
    return;
  }
  const top = `<div class="host-top"><h1>⚡ Reaktions-Buzzer</h1><span class="muted">Runde ${g.round}/${g.rounds}</span><div class="spacer"></div></div>`;
  const fs = g.false_starts.length ? `<div class="bz-false">Fehlstart: ${esc(g.false_starts.join(', '))}</div>` : '';
  let main;
  let right = '';
  if (g.phase === 'armed') {
    revealDeadline = 0;
    main = `<div class="bz-area armed"><div class="bz-big">Achtung …</div><div class="bz-sub">Erst drücken, wenn es grün wird!</div>${fs}</div>`;
  } else if (g.phase === 'go') {
    main = `<div class="bz-area go"><div class="bz-big">JETZT!</div><div class="bz-sub">${g.pressed}/${g.expected} gedrückt</div>${fs}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Auswerten</button>';
  } else {
    revealDeadline = Date.now() + (g.next_ms || 0);
    const rows = g.results.map((r) => `<li class="${r.false ? 'bad' : (r.place === 1 ? 'first' : '')}">
        <span>${r.false ? '✋' : `${r.place}.`} ${esc(r.name)}</span><span class="ms">${r.false ? 'Fehlstart' : `${r.ms} ms`}</span>
        <b class="${r.points > 0 ? 'plus' : ''}">${r.points > 0 ? '+' : ''}${fmt(r.points)}</b></li>`).join('');
    main = `<div class="bz-result"><ul>${rows || '<li class="muted">Niemand hat gedrückt</li>'}</ul></div>`;
    right = `<button id="next-btn" onclick="send({action:'game',cmd:'next'})">${g.round < g.rounds ? 'Nächste Runde' : 'Endstand'}</button>`;
  }
  $('game-view').innerHTML = `${top}<div></div>${main}
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickTimer();
}

// --- Zeit-Wette ---------------------------------------------------------------------------------------
function renderTimeBet(g) {
  if (g.phase === 'link') { renderLink(g, 'timebet'); return; }
  if (g.phase === 'final') { renderFinal(g.ranking, `${g.rounds} Läufe`); return; }
  const timer = g.phase === 'bet' ? '<div class="timer" id="timer">–</div>' : '';
  const top = `<div class="host-top"><h1>⏱️ Zeit-Wette</h1><span class="muted">Lauf ${g.round}/${g.rounds}</span><div class="spacer"></div>${timer}</div>`;
  const hints = [g.best ? `Bestzeit ${esc(g.best)}` : 'noch keine Bestzeit', g.last ? `zuletzt ${esc(g.last)}` : ''].filter(Boolean).join(' · ');
  const skip = '<button class="secondary" onclick="send({action:\'game\',cmd:\'skip\'})">Anderer Läufer</button>';
  let main;
  let right = '';
  if (g.phase === 'bet') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    revealDeadline = 0;
    const tiles = g.bettors.map((b) => `<span class="wwe-tile ${b.done ? 'ok' : ''}">${esc(b.name)}${b.done ? ' ✓' : ''}</span>`).join('');
    main = `<div class="tb-main"><div class="big-line">Wie schnell ist ${esc(g.runner_name)}?</div><div class="muted">${hints}</div>
      <div class="muted">📱 Alle anderen tippen ihre Schätzung am Handy</div><div class="wwe-tiles">${tiles}</div></div>`;
    right = `${skip}<button onclick="send({action:'game',cmd:'next'})">Wetten schließen</button>`;
  } else if (g.phase === 'go') {
    scaleSince = Date.now() - (g.waiting_s || 0) * 1000;
    const n = g.bettors.filter((b) => b.done).length;
    main = `<div class="tb-main"><div class="big-line">👉 ${esc(g.runner_name)} an die Waage!</div>
      <div class="muted">${n} Tipp${n === 1 ? '' : 's'} abgegeben · Warte auf den Lauf … <span id="wait-s"></span></div>${onlinePill(g)}</div>`;
    right = skip;
  } else {
    revealDeadline = Date.now() + (g.next_ms || 0);
    const r = g.result;
    const rows = r.rows.map((x) => `<li class="${x.place === 1 ? 'first' : ''}"><span>${x.place}. ${esc(x.name)}${x.exact ? ' ⭐' : ''}</span>
      <span class="ms">${esc(x.bet_text)}</span><span class="ms">±${esc(x.diff_text)}</span><b class="${x.points ? 'plus' : ''}">${x.points ? '+' + fmt(x.points) : '0'}</b></li>`).join('');
    main = `<div class="tb-main"><div class="muted">${esc(r.name)}</div><div class="result-time">${esc(r.time)}</div>
      ${r.best ? '<div class="pill ok">🏆 Neue Bestzeit!</div>' : ''}
      <div class="bz-result four"><ul>${rows || '<li class="muted">Keine Tipps</li>'}</ul></div></div>`;
    right = `<button id="next-btn" onclick="send({action:'game',cmd:'next'})">${g.round < g.rounds ? 'Nächster Lauf' : 'Endstand'}</button>`;
  }
  $('game-view').innerHTML = `${top}${g.phase === 'bet' ? '<div class="tbar"><div id="tbar-fill"></div></div>' : '<div></div>'}${main}
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickWait();
  tickTimer();
}

// --- Bluff-Quiz -----------------------------------------------------------------------------------

function progressTiles(list) {
  return `<div class="wwe-tiles">${(list || []).map((p) => `<span class="wwe-tile ${p.done ? 'ok' : ''} ${p.connected === false ? 'off' : ''}">${esc(p.name)}${p.done ? ' ✓' : ''}</span>`).join('')}</div>`;
}

function renderBluff(g) {
  if (g.phase === 'final') { renderFinal(g.ranking, `${g.total} Fragen`); return; }
  const running = g.phase === 'write' || g.phase === 'vote';
  const top = `<div class="host-top"><h1>🤥 Bluff-Quiz</h1><span class="muted">Frage ${g.index}/${g.total}</span><div class="spacer"></div>
    ${running ? '<div class="timer" id="timer">–</div>' : ''}</div>`;
  const q = `<div class="bl-q">${esc(g.question)}</div>`;
  let main;
  let right;
  if (running) {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    revealDeadline = 0;
  }
  if (g.phase === 'write') {
    main = `<div class="wwe-main">${q}<div class="muted">📱 Denkt euch am Handy eine glaubhafte falsche Antwort aus</div>${progressTiles(g.progress)}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Zur Abstimmung</button>';
  } else if (g.phase === 'vote') {
    const opts = g.options.map((o, i) => `<div class="bl-opt"><span class="bl-l">${LETTERS[i]}</span><span>${esc(o)}</span></div>`).join('');
    main = `<div class="wwe-main">${q}<div class="bl-opts">${opts}</div><div class="muted">📱 Welche Antwort ist die echte?</div>${progressTiles(g.progress)}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Auflösen</button>';
  } else {
    revealDeadline = Date.now() + (g.next_ms || 0);
    const opts = g.options.map((o, i) => {
      const who = o.truth ? '✓ Die Wahrheit' : (o.house ? 'Lüge vom Pi' : `Lüge von ${esc(o.authors.join(' & '))}`);
      return `<div class="bl-opt ${o.truth ? 'truth' : ''}"><span class="bl-l">${LETTERS[i]}</span><span class="bl-t">${esc(o.text)}<small>${who}</small></span>
        <span class="bl-v">${o.voters.length ? esc(o.voters.join(', ')) : '–'}</span></div>`;
    }).join('');
    const rows = (g.round || []).slice(0, 6).map((r) => `<li><span>${esc(r.name)}</span><b class="plus">+${fmt(r.points)}</b></li>`).join('');
    main = `<div class="quiz-main with-side"><div class="wwe-main" style="justify-content:flex-start">${q}<div class="bl-opts rev">${opts}</div></div>
      <div class="round-side"><h2>Diese Runde</h2><ul>${rows || '<li class="muted">keine Punkte</li>'}</ul></div></div>`;
    right = `<button id="next-btn" onclick="send({action:'game',cmd:'next'})">${g.index < g.total ? 'Nächste Frage' : 'Endstand'}</button>`;
  }
  $('game-view').innerHTML = `${top}${running ? '<div class="tbar"><div id="tbar-fill"></div></div>' : '<div></div>'}${main}
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickTimer();
}

// --- Undercover --------------------------------------------------------------------------------------

function renderUndercover(g) {
  if (g.phase === 'final') {
    const team = g.winner === 'civil' ? 'Die Bürger gewinnen' : 'Die Undercover gewinnen';
    renderFinal(g.ranking, `${team} · Bürger: ${g.words.civil} · Undercover: ${g.words.undercover} (${g.undercover.join(', ')})`);
    return;
  }
  const out = g.out.length ? `<div class="muted">Raus: ${g.out.map((o) => `${esc(o.name)} (${UC_ROLE[o.role]})`).join(', ')}</div>` : '';
  const top = `<div class="host-top"><h1>🕵️ Undercover</h1><span class="muted">Runde ${g.round} · ${g.undercover_count} Undercover im Spiel</span>
    <div class="spacer"></div>${g.phase === 'vote' ? `<span class="answered">${g.answered}/${g.expected} abgestimmt</span><div class="timer" id="timer">–</div>` : ''}</div>`;
  let main;
  let right;
  if (g.phase === 'hints') {
    revealDeadline = 0;
    const order = g.order.map((p, i) => `<li class="${p.connected ? '' : 'off'}"><span class="uc-n">${i + 1}</span>${esc(p.name)}</li>`).join('');
    main = `<div class="wwe-main"><div class="big-line">🗣️ Reihum ein Hinweiswort laut sagen</div>
      <div class="muted">Nicht zu deutlich – sonst erraten die Undercover euer Wort. Wer ist anders?</div>
      <ol class="uc-order">${order}</ol>${out}</div>`;
    right = '<button onclick="send({action:\'game\',cmd:\'vote\'})">Abstimmen</button>';
  } else if (g.phase === 'vote') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    revealDeadline = 0;
    main = `<div class="wwe-main"><div class="big-line">📱 Wer ist Undercover?</div><div class="muted">Am Handy abstimmen – wer die meisten Stimmen hat, fliegt raus.</div>
      ${progressTiles(g.order.map((p) => ({ name: p.name, done: p.voted, connected: p.connected })))}${out}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Auswerten</button>';
  } else {
    revealDeadline = Date.now() + (g.next_ms || 0);
    const l = g.last || {};
    let head;
    if (l.out) head = `<div class="big-line">${esc(l.out.name)} fliegt raus …</div><div class="uc-role ${l.out.role}">${UC_ROLE[l.out.role]}</div>`;
    else head = `<div class="big-line">${l.tie ? `Gleichstand (${esc(l.names.join(', '))})` : 'Keine Stimmen'} – niemand fliegt raus</div>`;
    const counts = (l.counts || []).map((c) => `<span class="wwe-tile">${esc(c.name)}: ${c.votes}</span>`).join('');
    const win = g.winner ? `<div class="uc-win">${g.winner === 'civil' ? '🎉 Die Bürger gewinnen!' : '🕵️ Die Undercover gewinnen!'}</div>` : '';
    main = `<div class="wwe-main">${head}<div class="wwe-tiles">${counts}</div>${win}</div>`;
    right = `<button id="next-btn" onclick="send({action:'game',cmd:'next'})">${g.winner ? 'Auflösung' : 'Nächste Runde'}</button>`;
  }
  $('game-view').innerHTML = `${top}${g.phase === 'vote' ? '<div class="tbar"><div id="tbar-fill"></div></div>' : '<div></div>'}${main}
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickTimer();
}

// --- Tabu ---------------------------------------------------------------------------------------------
function tabuScores(g) {
  return `<div class="tb-scores">${g.teams.map((t, i) => `<span class="tbs t${i} ${g.team === i && g.phase !== 'teams' ? 'on' : ''}">${esc(t.name)} <b>${t.score}</b></span>`).join('')}</div>`;
}

function renderTabu(g) {
  if (g.phase === 'final') {
    renderFinal(g.ranking, `${g.teams[0].name} ${g.teams[0].score} : ${g.teams[1].score} ${g.teams[1].name}`);
    return;
  }
  const timer = g.phase === 'play' ? '<div class="timer" id="timer">–</div>' : '';
  const top = `<div class="host-top"><h1>🤐 Tabu</h1>${g.phase !== 'teams' ? `<span class="muted">Zug ${g.turn}/${g.turns}</span>` : ''}
    <div class="spacer"></div>${g.phase !== 'teams' ? tabuScores(g) : ''}${timer}</div>`;
  let main;
  let right = '';
  revealDeadline = 0;
  if (g.phase === 'teams') {
    const cols = g.teams.map((t, i) => `<div class="tb-team t${i}"><h2>${esc(t.name)}</h2>${t.members.map((m) => `<div>${esc(m.name)}</div>`).join('')}</div>`).join('');
    main = `<div class="wwe-main"><div class="tb-teams">${cols}</div><div class="muted">Zufällig aufgeteilt – „Neu mischen“, bis es passt.</div></div>`;
    right = `<button class="secondary" onclick="send({action:'game',cmd:'shuffle'})">Neu mischen</button>
      <button onclick="send({action:'game',cmd:'start'})">Los</button>`;
  } else if (g.phase === 'ready') {
    main = `<div class="wwe-main"><div class="tb-who t${g.team}">${esc(g.teams[g.team].name)}</div>
      <div class="big-line">${esc(g.explainer_name)} erklärt</div>
      <div class="muted">📱 ${esc(g.explainer_name)} startet am Handy – das eigene Team rät laut, das andere passt auf verbotene Wörter auf.</div></div>`;
    right = `<button class="secondary" onclick="send({action:'game',cmd:'skip_turn'})">Überspringen</button>
      <button onclick="send({action:'game',cmd:'go'})">Start</button>`;
  } else {
    if (g.phase === 'play') {
      deadline = Date.now() + (g.remaining_ms || 0);
      durationMs = g.duration_ms || 1;
    }
    const icon = { right: '✓', skip: '⏭', tabu: '🚨' };
    const log = (g.log || []).slice().reverse().map((x) => `<span class="tb-log ${x.result}">${icon[x.result]} ${esc(x.w)}</span>`).join('');
    const right_n = (g.log || []).filter((x) => x.result === 'right').length;
    const tabu_n = (g.log || []).filter((x) => x.result === 'tabu').length;
    const head = g.phase === 'play'
      ? `<div class="tb-who t${g.team}">${esc(g.teams[g.team].name)}</div><div class="big-line">${esc(g.explainer_name)} erklärt …</div>`
      : `<div class="big-line">Zug vorbei: ${esc(g.explainer_name)}</div>`;
    main = `<div class="wwe-main">${head}<div class="tb-stat"><span>✓ ${right_n} erraten</span><span>🚨 ${tabu_n} Tabu</span></div>
      <div class="tb-logs">${log || '<span class="muted">Noch keine Karte erledigt</span>'}</div></div>`;
    right = g.phase === 'play'
      ? '<button class="secondary" onclick="send({action:\'game\',cmd:\'skip_turn\'})">Zug beenden</button>'
      : '<button onclick="send({action:\'game\',cmd:\'next\'})">Nächster Zug</button>';
  }
  $('game-view').innerHTML = `${top}${g.phase === 'play' ? '<div class="tbar"><div id="tbar-fill"></div></div>' : '<div></div>'}${main}
    <div class="host-bottom">${g.phase === 'teams' ? '<button class="secondary" onclick="send({action:\'end_game\'})">Abbrechen</button>' : endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickTimer();
}

// --- Heisse Kartoffel ----------------------------------------------------------------------------------
function renderPotato(g) {
  if (g.phase === 'final') {
    renderFinal(g.ranking, g.most_boom && g.most_boom.length
      ? `Am häufigsten explodiert: ${g.most_boom.join(', ')} (${g.most_boom_n}×)` : `${g.rounds} Runden`);
    return;
  }
  const top = `<div class="host-top"><h1>💣 Heiße Kartoffel</h1><span class="muted">Runde ${g.round}/${g.rounds}</span><div class="spacer"></div></div>`;
  const task = `<div class="pt-task">${esc(g.category)} mit <b>${esc(g.letter)}</b></div>`;
  const words = (g.words || []).slice().reverse().map((w, i) => `<span class="tb-log ${i === 0 ? 'right' : ''}">${esc(w.word)} <small>${esc(w.name)}</small></span>`).join('');
  let main;
  let right = '';
  if (g.phase === 'ready') {
    revealDeadline = 0;
    main = `<div class="wwe-main">${task}<div class="big-line">Die Bombe startet bei ${esc(g.holder_name)} …</div>
      <div class="muted">📱 Wer die Bombe hat, tippt ein passendes Wort – dann wandert sie weiter. Die Runde passt auf, ob es zur Kategorie passt.</div></div>`;
    right = '<button onclick="send({action:\'game\',cmd:\'go\'})">Zünden</button>';
  } else if (g.phase === 'play') {
    main = `<div class="wwe-main">${task}<div class="pt-bomb">💣</div><div class="big-line">${esc(g.holder_name)} hat die Bombe!</div>
      <div class="tb-logs">${words || '<span class="muted">Noch kein Wort</span>'}</div></div>`;
    right = (g.words || []).length ? '<button class="secondary" onclick="send({action:\'game\',cmd:\'reject\'})">Letztes Wort ungültig</button>' : '';
  } else {
    revealDeadline = Date.now() + (g.next_ms || 0);
    main = `<div class="wwe-main">${task}<div class="pt-boom">💥</div><div class="big-line">${esc(g.loser_name)} hatte die Bombe!</div>
      <div class="muted">${g.count} Wörter in dieser Runde · alle anderen +100</div><div class="tb-logs">${words}</div></div>`;
    right = `<button id="next-btn" onclick="send({action:'game',cmd:'next'})">${g.round < g.rounds ? 'Nächste Runde' : 'Endstand'}</button>`;
  }
  $('game-view').innerHTML = `${top}<div></div>${main}
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickTimer();
}

// --- Team-Staffel --------------------------------------------------------------------------------------
function relayTeams(g, compact) {
  return `<div class="tb-teams wide">${g.teams.map((t, i) => {
    const rows = compact
      ? t.times.map((x) => `<div class="rl-row"><span>${esc(x.name)}</span><b>${x.time ? esc(x.time) : '–'}</b></div>`).join('')
      : t.members.map((m) => `<div>${esc(m.name)}</div>`).join('');
    return `<div class="tb-team t${i} ${g.team === i ? 'on' : ''}"><h2>${esc(t.name)}${t.avg ? `<span class="rl-avg">Ø ${esc(t.avg)}</span>` : ''}</h2>${rows || '<div class="muted">noch keine Zeit</div>'}</div>`;
  }).join('')}</div>`;
}

function renderRelay(g) {
  if (g.phase === 'link') { renderLink(g, 'relay'); return; }
  if (g.phase === 'final') {
    const t = g.winner === null || g.winner === undefined ? 'Unentschieden' : `${g.teams[g.winner].name} gewinnt (Ø ${g.teams[g.winner].avg})`;
    renderFinal(g.ranking, `${t}${g.fastest_name ? ` · Schnellste Zeit: ${g.fastest_name}` : ''}`);
    return;
  }
  const top = scaleTop('relay', g.phase === 'teams' ? 'Teams' : `Lauf ${g.run}/${g.runs}`);
  let main;
  let right = '';
  if (g.phase === 'teams') {
    revealDeadline = 0;
    main = `<div class="wwe-main">${relayTeams(g, false)}<div class="muted">Zufällig aufgeteilt – „Neu mischen“, bis es passt. Es zählt die Durchschnittszeit.</div></div>`;
    right = `<button class="secondary" onclick="send({action:'game',cmd:'shuffle'})">Neu mischen</button>
      <button onclick="send({action:'game',cmd:'go'})">Los</button>`;
  } else if (g.phase === 'turn') {
    revealDeadline = 0;
    scaleSince = Date.now() - (g.waiting_s || 0) * 1000;
    main = `<div class="wwe-main"><div class="tb-who t${g.team}">${esc(g.teams[g.team].name)}</div>
      <div class="big-line">👉 ${esc(g.runner_name)} an die Waage!</div><div class="muted">Warte auf den Lauf … <span id="wait-s"></span></div>${onlinePill(g)}
      ${relayTeams(g, true)}</div>`;
    right = '<button class="secondary" onclick="if(confirm(\'Überspringen? Wer nicht misst, zählt nicht.\')) send({action:\'game\',cmd:\'skip\'})">Überspringen</button>';
  } else {
    revealDeadline = Date.now() + (g.next_ms || 0);
    main = `<div class="wwe-main"><div class="muted">${esc(g.runner_name)}</div><div class="result-time">${esc(g.last || '–')}</div>${relayTeams(g, true)}</div>`;
    right = '<button id="next-btn" onclick="send({action:\'game\',cmd:\'next\'})">Weiter</button>';
  }
  $('game-view').innerHTML = `${top}<div></div>${main}
    <div class="host-bottom">${g.phase === 'teams' ? '<button class="secondary" onclick="send({action:\'end_game\'})">Abbrechen</button>' : endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickWait();
  tickTimer();
}

// --- Werwolf -------------------------------------------------------------------------------------------
const WW_HOW = { wolf: 'von den Werwölfen geholt', poison: 'vergiftet', vote: 'vom Dorf verbannt', hunter: 'vom Jäger mitgenommen' };

function wwDeaths(list) {
  return (list || []).map((d) => `<div class="ww-death"><span class="ww-ic">${WW_ICON[d.role]}</span><b>${esc(d.name)}</b>
    <span>${WW_ROLE[d.role]} · ${WW_HOW[d.how] || ''}</span></div>`).join('');
}

function renderWerwolf(g) {
  if (g.phase === 'final') {
    const wolves = (g.roles || []).filter((r) => r.role === 'wolf').map((r) => r.name);
    renderFinal(g.ranking, `${g.winner === 'village' ? '🏡 Das Dorf gewinnt' : '🐺 Die Werwölfe gewinnen'} · Werwölfe: ${wolves.join(', ')}`);
    return;
  }
  const night = g.phase === 'night' || g.phase === 'witch' || g.phase === 'roles';
  const timed = ['night', 'witch', 'hunter', 'vote'].includes(g.phase);
  const label = night ? `Nacht ${Math.max(1, g.night)}` : `Tag ${g.day || 1}`;
  const top = `<div class="host-top"><h1>🐺 Werwolf</h1><span class="muted">${label} · ${g.alive.length} leben</span><div class="spacer"></div>
    ${timed ? '<div class="timer" id="timer">–</div>' : ''}</div>`;
  if (timed) {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
  }
  revealDeadline = 0;
  const dead = g.dead.length ? `<div class="ww-dead">💀 ${g.dead.map((d) => `${esc(d.name)} (${WW_ROLE[d.role]})`).join(' · ')}</div>` : '';
  const alive = `<div class="wwe-tiles">${g.alive.map((p) => `<span class="wwe-tile ${p.connected ? '' : 'off'}">${esc(p.name)}</span>`).join('')}</div>`;
  let main;
  let right = '';
  if (g.phase === 'roles') {
    const n = g.counts.players;
    const villagers = Math.max(0, n - g.counts.wolves - 3);
    main = `<div class="wwe-main"><div class="big-line">📱 Schaut euch eure Rolle an – und verratet sie nicht!</div>
      <div class="muted">Im Spiel: ${g.counts.wolves} Werw${g.counts.wolves === 1 ? 'olf' : 'ölfe'} · Seherin · Hexe · Jäger${villagers ? ` · ${villagers} Dorfbewohner` : ''}</div>
      <div class="muted">${g.seen}/${g.expected} haben ihre Rolle gesehen</div></div>`;
    right = '<button onclick="send({action:\'game\',cmd:\'night\'})">🌙 Die Nacht beginnt</button>';
  } else if (g.phase === 'night') {
    main = `<div class="wwe-main"><div class="ww-moon">🌙</div><div class="big-line">Es ist Nacht im Dorf …</div>
      <div class="muted">📱 Alle tippen jetzt am Handy – so sieht niemand, wer Werwolf ist.</div><div class="muted">${g.acted}/${g.expected} fertig</div>${dead}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Weiter</button>';
  } else if (g.phase === 'witch') {
    main = `<div class="wwe-main"><div class="ww-moon">🧪</div><div class="big-line">Die Nacht geht zu Ende …</div>
      <div class="muted">📱 Alle tippen „Weiter“ – die Hexe entscheidet heimlich.</div><div class="muted">${g.acted}/${g.expected} fertig</div></div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Weiter</button>';
  } else if (g.phase === 'dawn') {
    main = `<div class="wwe-main"><div class="ww-moon">☀️</div><div class="big-line">Das Dorf erwacht …</div>
      ${g.recent.length ? wwDeaths(g.recent) : '<div class="big-line">Niemand ist gestorben!</div>'}</div>`;
    right = '<button onclick="send({action:\'game\',cmd:\'next\'})">Weiter</button>';
  } else if (g.phase === 'hunter') {
    main = `<div class="wwe-main"><div class="ww-moon">🏹</div><div class="big-line">${esc(g.hunter_name)} war der Jäger …</div>
      <div class="muted">📱 … und nimmt jetzt jemanden mit.</div>${wwDeaths(g.recent)}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Niemanden</button>';
  } else if (g.phase === 'day') {
    main = `<div class="wwe-main"><div class="big-line">☀️ Diskutiert! Wer ist ein Werwolf?</div>${wwDeaths(g.recent)}${alive}${dead}</div>`;
    right = '<button onclick="send({action:\'game\',cmd:\'vote\'})">Abstimmen</button>';
  } else if (g.phase === 'vote') {
    main = `<div class="wwe-main"><div class="big-line">📱 Wer soll das Dorf verlassen?</div>
      <div class="muted">${g.answered}/${g.expected} abgestimmt · Mehrheit scheidet aus, bei Gleichstand niemand</div>
      ${progressTiles(g.alive.map((p) => ({ name: p.name, done: g.voted.includes(p.name), connected: p.connected })))}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Auswerten</button>';
  } else {
    const v = g.verdict || {};
    const head = v.out ? `<div class="big-line">${esc(v.out.name)} muss gehen …</div><div class="uc-role ${v.out.role === 'wolf' ? 'undercover' : 'civil'}">${WW_ICON[v.out.role]} ${WW_ROLE[v.out.role]}</div>`
      : `<div class="big-line">${v.tie ? `Gleichstand (${esc(v.names.join(', '))})` : 'Keine Stimmen'} – niemand muss gehen</div>`;
    const counts = (v.counts || []).map((c) => `<span class="wwe-tile">${esc(c.name)}: ${c.votes}</span>`).join('');
    main = `<div class="wwe-main">${head}<div class="wwe-tiles">${counts}</div></div>`;
    right = '<button onclick="send({action:\'game\',cmd:\'next\'})">Weiter</button>';
  }
  $('game-view').innerHTML = `${top}${timed ? '<div class="tbar"><div id="tbar-fill"></div></div>' : '<div></div>'}<div class="ww-wrap ${night ? 'night' : ''}">${main}</div>
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickTimer();
}

