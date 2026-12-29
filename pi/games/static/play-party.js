// Handy: Partyspiele (nach common.js, vor play.js geladen).
'use strict';

// --- Wer wuerde eher ...? --------------------------------------------------------------------------------

function wweVote(id) {
  sendGame({ vote: id });
  document.querySelectorAll('.vote-list button').forEach((b) => b.classList.toggle('picked', b.dataset.id === id));
  $('q-wait').textContent = 'Stimme gespeichert – du kannst sie noch ändern.';
}

function renderWwePhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') { renderFinalPhone('Wer würde eher', g.ranking, you); return; }
  const head = `<div class="qmeta"><span>Frage ${g.index}/${g.total}</span>${g.phase === 'question' ? '<span id="p-timer"></span>' : ''}</div>
    <div class="qsmall"><small class="muted">Wer würde eher …</small><br>${esc(wweText(g.question))}</div>`;
  if (g.phase === 'question') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    const key = `wwe:q:${g.index}`;
    if (key === viewKey && $('q-wait')) { tickTimer(); return; }
    viewKey = key;
    const list = g.players.map((p) => `<button class="secondary ${g.my_vote === p.id ? 'picked' : ''}" data-id="${esc(p.id)}"
      onclick="wweVote('${esc(p.id)}')">${esc(p.name)}${p.id === g.me ? ' <small>(du)</small>' : ''}</button>`).join('');
    view.innerHTML = `${head}<div class="ptbar"><div id="p-tbar"></div></div>
      <div class="vote-list">${list}</div>
      <div class="status" id="q-wait">${g.my_vote ? 'Stimme gespeichert – du kannst sie noch ändern.' : ''}</div>`;
    tickTimer();
    return;
  }
  viewKey = `wwe:r:${g.index}`;
  const names = Object.fromEntries(g.players.map((p) => [p.id, p.name]));
  const top = g.result.top.length ? g.result.top.join(' & ') : 'Niemand';
  const mine = g.my_vote ? `Deine Stimme: <b>${esc(names[g.my_vote] || '?')}</b>` : 'Du hast nicht abgestimmt.';
  view.innerHTML = `${head}<div class="result ${g.my_points ? 'good' : 'none'}"><div class="sub">Die meisten Stimmen</div>
    <div class="big">${esc(top)}</div><div class="sub">${mine}${g.my_points ? ` · +${g.my_points}` : ''}</div></div>`;
}

// --- Reaktions-Buzzer ---------------------------------------------------------------------------------
let buzzState = '';

function buzz(ev) {
  if (ev) ev.preventDefault();
  if (buzzState !== 'armed' && buzzState !== 'go') return;
  sendGame({ buzz: true });
  const el = $('bz-btn');
  if (el) {
    el.className = `bz-btn ${buzzState === 'armed' ? 'bad' : 'done'}`;
    el.innerHTML = buzzState === 'armed' ? '<b>Zu früh!</b><span>Fehlstart</span>' : '<b>Gedrückt!</b><span>warte auf die anderen …</span>';
  }
  buzzState = 'pressed';
}

function renderBuzzerPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') { buzzState = ''; renderFinalPhone('Buzzer', g.ranking, you); return; }
  const head = `<div class="qmeta"><span>⚡ Buzzer · Runde ${g.round}/${g.rounds}</span></div>`;
  if (g.phase === 'armed' || g.phase === 'go') {
    let cls;
    let inner;
    if (g.false_start) { cls = 'bad'; inner = '<b>Zu früh!</b><span>Fehlstart – nächste Runde wieder</span>'; buzzState = 'pressed'; }
    else if (g.pressed_me) { cls = 'done'; inner = '<b>Gedrückt!</b><span>warte auf die anderen …</span>'; buzzState = 'pressed'; }
    else if (g.phase === 'armed') { cls = 'armed'; inner = '<b>Warten …</b><span>Erst drücken, wenn es grün wird</span>'; buzzState = 'armed'; }
    else { cls = 'go'; inner = '<b>JETZT!</b><span>Drücken!</span>'; buzzState = 'go'; }
    view.innerHTML = `${head}<button id="bz-btn" class="bz-btn ${cls}" onpointerdown="buzz(event)">${inner}</button>`;
    return;
  }
  buzzState = '';
  const m = g.mine;
  let body;
  if (!m) body = '<div class="result none"><div class="big">Nicht gedrückt</div></div>';
  else if (m.false) body = `<div class="result bad"><div class="big">Fehlstart</div><div class="sub">${m.points} Punkte</div></div>`;
  else body = `<div class="result ${m.place === 1 ? 'good' : 'none'}"><div class="big">${m.ms} ms</div><div class="sub">Platz ${m.place}${m.points ? ` · +${m.points}` : ''}</div></div>`;
  const list = (g.results || []).map((r) => `<li class="${r.id === g.me ? 'me' : ''}"><span style="flex:1">${r.false ? '✋' : `${r.place}.`} ${esc(r.name)}</span><b>${r.false ? 'zu früh' : `${r.ms} ms`}</b></li>`).join('');
  view.innerHTML = `${head}${body}<ul>${list}</ul>`;
}

// --- Zeit-Wette ---------------------------------------------------------------------------------------
function timeBet(ev) {
  ev.preventDefault();
  const input = $('tb-input');
  const v = input.value.trim();
  if (!v) return;
  sendGame({ bet: v });
  $('q-wait').textContent = `Tipp gespeichert: ${v.replace('.', ',')} s – du kannst ihn noch ändern.`;
  input.blur();
}

function renderTimeBetPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'link') { renderLinkPhone(g, 'Zeit-Wette'); return; }
  if (g.phase === 'final') { renderFinalPhone('Zeit-Wette', g.ranking, you); return; }
  const head = `<div class="qmeta"><span>⏱️ Zeit-Wette · Lauf ${g.round}/${g.rounds}</span>${g.phase === 'bet' ? '<span id="p-timer"></span>' : ''}</div>`;
  const hints = [g.best ? `Bestzeit ${esc(g.best)}` : '', g.last ? `zuletzt ${esc(g.last)}` : ''].filter(Boolean).join(' · ');
  const runnerMe = g.runner === g.me;
  if (g.phase === 'bet') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    const key = `tb:bet:${g.round}:${g.runner}`;
    if (key === viewKey && (runnerMe || $('tb-input'))) { tickTimer(); return; }
    viewKey = key;
    if (runnerMe) {
      vibrateOnce(key);
      view.innerHTML = `${head}<div class="result good"><div class="big">⏱️ Du läufst gleich!</div>
        <div class="sub">Die anderen schätzen gerade deine Zeit.${hints ? `<br>${hints}` : ''}</div></div><div class="ptbar"><div id="p-tbar"></div></div>`;
    } else {
      view.innerHTML = `${head}<div class="qsmall">Wie schnell ist <b>${esc(g.runner_name)}</b>?</div>
        ${hints ? `<div class="status" style="text-align:left">${hints}</div>` : ''}
        <div class="ptbar"><div id="p-tbar"></div></div>
        <form class="est-row" onsubmit="timeBet(event)"><input id="tb-input" inputmode="decimal" autocomplete="off" placeholder="z. B. 5,2"
          value="${g.my_bet ? esc(g.my_bet.replace(' s', '')) : ''}"><span class="unit">s</span><button>OK</button></form>
        <div class="status" id="q-wait">${g.my_bet ? `Tipp gespeichert: ${esc(g.my_bet)} – du kannst ihn noch ändern.` : ''}</div>`;
    }
    tickTimer();
    return;
  }
  viewKey = `tb:${g.phase}:${g.round}:${g.runner}`;
  if (g.phase === 'go') {
    let body;
    if (runnerMe) {
      vibrateOnce(`tb:go:${g.round}`);
      body = '<div class="result good"><div class="big">⏱️ Ab an die Waage!</div></div>';
    } else {
      body = `<div class="turn-line"><b>${esc(g.runner_name)}</b> ist an der Waage</div>
        <div class="status">${g.my_bet ? `Dein Tipp: <b>${esc(g.my_bet)}</b>` : 'Kein Tipp abgegeben'}</div>`;
    }
    if (!g.online) body += '<div class="status">Die Waage ist gerade offline – der Lauf kommt trotzdem an.</div>';
    view.innerHTML = `${head}${body}`;
    return;
  }
  const r = g.result;
  const m = g.mine;
  const mine = m ? `<div class="sub">Dein Tipp ${esc(m.bet_text)} · daneben ±${esc(m.diff_text)}${m.exact ? ' ⭐' : ''}</div>
    <div class="sub">${m.points ? `Platz ${m.place} · +${m.points}` : `Platz ${m.place}`}</div>` : '';
  view.innerHTML = `${head}<div class="result ${m && m.place === 1 ? 'good' : 'none'}"><div class="sub">${esc(r.name)}</div>
    <div class="big">${esc(r.time)}</div>${r.best ? '<div class="sub">🏆 Neue Bestzeit!</div>' : ''}${mine}</div>
    <ul>${r.rows.map((x) => `<li class="${x.id === g.me ? 'me' : ''}"><span style="flex:1">${x.place}. ${esc(x.name)}</span><b>${esc(x.bet_text)}</b></li>`).join('')}</ul>`;
}

// --- Bluff-Quiz -------------------------------------------------------------------------------------

function bluffLie(ev) {
  ev.preventDefault();
  const input = $('bl-input');
  const v = input.value.trim();
  if (!v) return;
  sendGame({ lie: v });
  $('q-wait').textContent = `Gespeichert: „${v}“ – du kannst sie noch ändern.`;
  input.blur();
}

function bluffPick(i) {
  sendGame({ pick: i });
  document.querySelectorAll('.vote-list button').forEach((b) => b.classList.toggle('picked', Number(b.dataset.i) === i));
  $('q-wait').textContent = 'Gewählt – du kannst noch umentscheiden.';
}

function renderBluffPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') { renderFinalPhone('Bluff-Quiz', g.ranking, you); return; }
  const running = g.phase === 'write' || g.phase === 'vote';
  const head = `<div class="qmeta"><span>🤥 Frage ${g.index}/${g.total}</span>${running ? '<span id="p-timer"></span>' : ''}</div>
    <div class="qsmall">${esc(g.question)}</div>`;
  if (running) {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
  }
  const key = `bluff:${g.phase}:${g.index}`;
  if (g.phase === 'write') {
    if (key === viewKey && $('bl-input')) { tickTimer(); return; }
    viewKey = key;
    view.innerHTML = `${head}<div class="ptbar"><div id="p-tbar"></div></div>
      <div class="status" style="text-align:left">Erfinde eine Antwort, auf die die anderen reinfallen.</div>
      <form class="est-row" onsubmit="bluffLie(event)"><input id="bl-input" maxlength="40" autocomplete="off" placeholder="Deine Lüge"
        value="${esc(g.my_lie || '')}"><button>OK</button></form>
      <div class="status" id="q-wait">${g.my_lie ? `Gespeichert: „${esc(g.my_lie)}“ – du kannst sie noch ändern.` : ''}</div>`;
    tickTimer();
    return;
  }
  if (g.phase === 'vote') {
    if (key === viewKey && $('q-wait')) { tickTimer(); return; }
    viewKey = key;
    const list = g.options.map((o, i) => {
      const own = (g.mine || []).includes(i);
      return `<button class="secondary ${g.my_pick === i ? 'picked' : ''}" data-i="${i}" ${own ? 'disabled' : ''}
        onclick="bluffPick(${i})"><b>${LETTERS[i]}</b> ${esc(o)}${own ? ' <small>(deine)</small>' : ''}</button>`;
    }).join('');
    view.innerHTML = `${head}<div class="ptbar"><div id="p-tbar"></div></div><div class="status" style="text-align:left">Welche Antwort ist die echte?</div>
      <div class="vote-list one">${list}</div><div class="status" id="q-wait">${g.my_pick !== null && g.my_pick !== undefined ? 'Gewählt – du kannst noch umentscheiden.' : ''}</div>`;
    tickTimer();
    return;
  }
  viewKey = key;
  const big = g.my_pick === null || g.my_pick === undefined ? 'Nicht gewählt' : (g.my_right ? 'Richtig!' : 'Reingefallen!');
  view.innerHTML = `${head}<div class="result ${g.my_right ? 'good' : 'bad'}"><div class="big">${big}</div>
    <div class="sub">Richtig war: <b>${esc(g.truth)}</b></div>${g.my_points ? `<div class="sub">+${fmt(g.my_points)} Punkte</div>` : ''}</div>`;
}

// --- Undercover --------------------------------------------------------------------------------------
let ucShow = false;

function ucToggle() { ucShow = !ucShow; const el = $('uc-word'); if (el) el.classList.toggle('shown', ucShow); }

function ucVote(id) {
  sendGame({ vote: id });
  document.querySelectorAll('.vote-list button').forEach((b) => b.classList.toggle('picked', b.dataset.id === id));
  $('q-wait').textContent = 'Stimme gespeichert – du kannst sie noch ändern.';
}

function renderUndercoverPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') {
    ucShow = false;
    const won = g.my_role && g.my_role === g.winner;
    const me = (g.ranking || []).find((r) => r.name === you.name) || {};
    view.innerHTML = `<div class="qmeta"><span>🕵️ Undercover vorbei</span></div>
      <div class="result ${won ? 'good' : (g.my_role ? 'bad' : 'none')}"><div class="big">${g.winner === 'civil' ? 'Bürger gewinnen' : 'Undercover gewinnen'}</div>
      ${g.my_role ? `<div class="sub">Du warst ${UC_ROLE[g.my_role]}${me.points ? ` · +${fmt(me.points)}` : ''}</div>` : ''}
      <div class="sub">Bürger: <b>${esc(g.words.civil)}</b> · Undercover: <b>${esc(g.words.undercover)}</b></div>
      <div class="sub">Undercover: ${esc(g.undercover.join(', '))}</div></div>
      <div class="status">Gleich geht es am Bildschirm weiter.</div>`;
    return;
  }
  const head = `<div class="qmeta"><span>🕵️ Undercover · Runde ${g.round}</span>${g.phase === 'vote' ? '<span id="p-timer"></span>' : ''}</div>`;
  if (!g.playing) { view.innerHTML = `${head}<div class="turn-line">Du schaust zu.</div>`; return; }
  const word = `<button id="uc-word" class="uc-word ${ucShow ? 'shown' : ''}" onclick="ucToggle()"><span class="hide">Antippen: dein geheimes Wort</span>
    <span class="show">${esc(g.word)}</span></button>`;
  const outLine = g.alive ? '' : '<div class="result bad"><div class="big">Du bist raus</div><div class="sub">Nicht verraten, was du weißt!</div></div>';
  if (g.phase === 'hints') {
    viewKey = `uc:h:${g.round}`;
    const pos = g.order.findIndex((p) => p.id === g.me);
    view.innerHTML = `${head}${word}${outLine}
      ${g.alive ? `<div class="turn-line">Sag reihum ein Hinweiswort${pos >= 0 ? ` – du bist <b>${pos + 1}.</b>` : ''}</div>` : ''}
      <div class="status">Pass auf: wer passt nicht zu deinem Wort?</div>`;
    return;
  }
  if (g.phase === 'vote') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    const key = `uc:v:${g.round}`;
    if (key === viewKey && $('q-wait')) { tickTimer(); return; }
    viewKey = key;
    const list = g.alive ? g.order.filter((p) => p.id !== g.me).map((p) => `<button class="secondary ${g.my_vote === p.id ? 'picked' : ''}" data-id="${esc(p.id)}"
      onclick="ucVote('${esc(p.id)}')">${esc(p.name)}</button>`).join('') : '';
    view.innerHTML = `${head}${word}${outLine}<div class="ptbar"><div id="p-tbar"></div></div>
      ${g.alive ? '<div class="qsmall">Wer ist Undercover?</div>' : ''}<div class="vote-list">${list}</div>
      <div class="status" id="q-wait">${g.my_vote ? 'Stimme gespeichert – du kannst sie noch ändern.' : ''}</div>`;
    tickTimer();
    return;
  }
  viewKey = `uc:r:${g.round}`;
  const l = g.last || {};
  const line = l.out ? `<b>${esc(l.out.name)}</b> ist raus – war <b>${UC_ROLE[l.out.role]}</b>` : 'Niemand fliegt raus';
  view.innerHTML = `${head}${word}<div class="turn-line">${line}</div>
    ${g.winner ? `<div class="result good"><div class="big">${g.winner === 'civil' ? 'Die Bürger gewinnen!' : 'Die Undercover gewinnen!'}</div></div>` : ''}`;
}

// --- Tabu ---------------------------------------------------------------------------------------------
const TEAM_COLORS = ['t0', 't1'];
let tabuWord = '';

function tabuCard(c) {
  return `<div class="tabu-card"><div class="tw">${esc(c.w)}</div><ul>${c.t.map((t) => `<li>${esc(t)}</li>`).join('')}</ul></div>`;
}

function renderTabuPhone(g, you) {
  const view = $('view-game');
  const myTeam = g.my_team;
  const teamName = myTeam === null || myTeam === undefined ? '' : g.teams[myTeam].name;
  if (g.phase === 'final') {
    const won = g.winner === null ? 'Unentschieden' : `${g.teams[g.winner].name} gewinnt`;
    renderFinalPhone('Tabu', g.ranking, you);
    view.querySelector('.qmeta').insertAdjacentHTML('afterend', `<div class="result ${g.winner === myTeam ? 'good' : 'none'}"><div class="big">${esc(won)}</div>
      <div class="sub">${esc(g.teams[0].name)} ${g.teams[0].score} : ${g.teams[1].score} ${esc(g.teams[1].name)}</div></div>`);
    return;
  }
  const scores = g.teams.map((t, i) => `${esc(t.name)} <b>${t.score}</b>`).join(' · ');
  const head = `<div class="qmeta"><span class="tb-mine ${TEAM_COLORS[myTeam] || ''}">${teamName ? esc(teamName) : 'Zuschauer'}</span>${g.phase === 'play' ? '<span id="p-timer"></span>' : `<span>${scores}</span>`}</div>`;
  if (g.phase === 'teams') {
    const mine = myTeam === null || myTeam === undefined ? [] : g.teams[myTeam].members;
    view.innerHTML = `${head}<div class="turn-line">Du bist in <b>${esc(teamName || '–')}</b></div>
      <ul>${mine.map((m) => `<li class="${m.id === g.me ? 'me' : ''}">${esc(m.name)}</li>`).join('')}</ul>
      <div class="status">Die Spielleitung kann die Teams noch neu mischen.</div>`;
    return;
  }
  if (g.phase === 'ready') {
    if (g.explainer === g.me) {
      vibrateOnce(`tabu:${g.turn}`);
      view.innerHTML = `${head}<div class="result good"><div class="big">Du erklärst!</div><div class="sub">Dein Team rät laut. Verbotene Wörter sind tabu.</div></div>
        <button class="wide" onclick="sendGame({go:true})">Start</button>`;
    } else {
      const same = myTeam === g.team;
      view.innerHTML = `${head}<div class="turn-line"><b>${esc(g.explainer_name)}</b> erklärt für ${esc(g.teams[g.team].name)}</div>
        <div class="status">${same ? 'Gleich laut mitraten!' : (myTeam === null || myTeam === undefined ? '' : 'Pass auf, ob ein verbotenes Wort fällt!')}</div>`;
    }
    return;
  }
  if (g.phase === 'play') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    let body;
    if (g.role === 'explainer') {
      body = `${tabuCard(g.card)}<div class="tabu-btns"><button class="secondary" onclick="sendGame({card:'skip'})">⏭ Weiter</button>
        <button class="ok" onclick="sendGame({card:'right'})">✓ Erraten</button></div>`;
    } else if (g.role === 'watcher') {
      tabuWord = g.card.w;
      body = `${tabuCard(g.card)}<button class="wide danger" onclick="sendGame({ card: 'tabu', w: tabuWord })">🚨 Tabu!</button>
        <div class="status">Drücken, wenn ${esc(g.explainer_name)} ein verbotenes Wort sagt.</div>`;
    } else if (g.role === 'guesser') {
      body = `<div class="result good"><div class="big">Rate laut!</div><div class="sub">${esc(g.explainer_name)} erklärt dir die Begriffe.</div></div>`;
    } else {
      body = '<div class="turn-line">Du schaust zu.</div>';
    }
    view.innerHTML = `${head}<div class="ptbar"><div id="p-tbar"></div></div>${body}`;
    tickTimer();
    return;
  }
  const r = (g.log || []).filter((x) => x.result === 'right').length;
  view.innerHTML = `${head}<div class="turn-line">Zug vorbei: <b>${esc(g.explainer_name)}</b> – ${r} erraten</div>
    <div class="status">${scores}</div>`;
}

// --- Heisse Kartoffel -----------------------------------------------------------------------------------
function potatoWord(ev) {
  ev.preventDefault();
  const input = $('pt-input');
  const v = input.value.trim();
  if (!v) return;
  sendGame({ word: v });
  $('q-wait').textContent = 'Wird geprüft …';
}

function renderPotatoPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') { renderFinalPhone('Heiße Kartoffel', g.ranking, you); return; }
  const head = `<div class="qmeta"><span>💣 Runde ${g.round}/${g.rounds}</span><span>${g.count} Wörter</span></div>
    <div class="pt-task small">${esc(g.category)} mit <b>${esc(g.letter)}</b></div>`;
  const mine = g.holder === g.me;
  if (g.phase === 'play' && mine) {
    const key = `pt:${g.round}:${g.count}`;
    if (key === viewKey && $('pt-input')) return;
    viewKey = key;
    vibrateOnce(key);
    view.innerHTML = `${head}<div class="pt-hot">💣 Du hast die Bombe!</div>
      <form class="est-row" onsubmit="potatoWord(event)"><input id="pt-input" maxlength="30" autocomplete="off" autocapitalize="words"
        placeholder="${esc(g.letter)} …"><button>Weg damit</button></form><div class="status" id="q-wait"></div>`;
    $('pt-input').focus();
    return;
  }
  viewKey = `pt:${g.phase}:${g.round}:${g.holder}`;
  const last = (g.words || []).slice(-3).reverse().map((w) => `<li><span style="flex:1">${esc(w.word)}</span><small>${esc(w.name)}</small></li>`).join('');
  let body;
  if (g.phase === 'ready') body = `<div class="turn-line">Gleich geht's los – die Bombe startet bei <b>${esc(g.holder_name)}</b></div>`;
  else if (g.phase === 'play') body = `<div class="turn-line"><b>${esc(g.holder_name)}</b> hat die Bombe …</div>`;
  else {
    const boom = g.loser === g.me;
    body = `<div class="result ${boom ? 'bad' : 'good'}"><div class="big">${boom ? '💥 Bumm – erwischt!' : `💥 ${esc(g.loser_name)} hat's erwischt`}</div>
      ${g.my_points ? `<div class="sub">+${g.my_points} Punkte</div>` : ''}</div>`;
  }
  view.innerHTML = `${head}${body}${last ? `<ul>${last}</ul>` : ''}`;
}

// --- Team-Staffel ---------------------------------------------------------------------------------------
function renderRelayPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'link') { renderLinkPhone(g, 'Team-Staffel'); return; }
  if (g.phase === 'final') {
    renderFinalPhone('Team-Staffel', g.ranking, you);
    const t = g.winner === null || g.winner === undefined ? 'Unentschieden' : `${g.teams[g.winner].name} gewinnt`;
    view.querySelector('.qmeta').insertAdjacentHTML('afterend', `<div class="result ${g.winner === g.my_team ? 'good' : 'none'}"><div class="big">${esc(t)}</div>
      <div class="sub">${g.teams.map((x) => `${esc(x.name)} Ø ${esc(x.avg || '–')}`).join(' · ')}</div></div>`);
    return;
  }
  const team = g.my_team === null || g.my_team === undefined ? null : g.teams[g.my_team];
  const head = `<div class="qmeta"><span class="tb-mine t${g.my_team}">${team ? esc(team.name) : 'Zuschauer'}</span><span>${g.phase === 'teams' ? 'Teams' : `Lauf ${g.run}/${g.runs}`}</span></div>`;
  let body;
  if (g.phase === 'teams') {
    body = `<div class="turn-line">Du bist in <b>${team ? esc(team.name) : '–'}</b></div>
      <ul>${team ? team.members.map((m) => `<li class="${m.id === g.me ? 'me' : ''}">${esc(m.name)}</li>`).join('') : ''}</ul>`;
  } else if (g.phase === 'turn' && g.runner === g.me) {
    vibrateOnce(`relay:${g.run}`);
    body = '<div class="result good"><div class="big">🏃 Du bist dran!</div><div class="sub">Ab an die Waage.</div></div>';
  } else if (g.phase === 'turn') {
    body = `<div class="turn-line"><b>${esc(g.runner_name)}</b> (${esc(g.teams[g.team].name)}) ist an der Waage</div>`;
  } else {
    body = `<div class="result none"><div class="sub">${esc(g.runner_name)}</div><div class="big">${esc(g.last || '–')}</div></div>`;
  }
  const avgs = g.teams.map((x) => `<li><span style="flex:1">${esc(x.name)}</span><b>${x.avg ? `Ø ${esc(x.avg)}` : '–'}</b></li>`).join('');
  view.innerHTML = `${head}${body}${g.phase === 'teams' ? '' : `<ul>${avgs}</ul>`}`;
}

// --- Werwolf ---------------------------------------------------------------------------------------------
const WW_TEXT = {
  wolf: 'Nachts wählst du mit dem Rudel ein Opfer. Tagsüber: unauffällig bleiben!',
  seer: 'Jede Nacht darfst du bei einem Spieler sehen, ob er ein Werwolf ist.',
  witch: 'Du hast einen Heiltrank und einen Gifttrank – jeden einmal.',
  hunter: 'Wenn du stirbst, nimmst du jemanden mit.',
  villager: 'Finde mit den anderen die Werwölfe!',
};
let wwShow = false;

function wwToggle() { wwShow = !wwShow; const el = $('ww-card'); if (el) el.classList.toggle('shown', wwShow); }
function wwPick(id) { sendGame({ target: id }); }

function wwButtons(list, picked, fn) {
  return `<div class="vote-list">${list.map((p) => `<button class="secondary ${picked === p.id ? 'picked' : ''}" onclick="${fn}('${esc(p.id)}')">${esc(p.name)}</button>`).join('')}</div>`;
}

function renderWerwolfPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') {
    wwShow = false;
    const won = g.my_role && ((g.my_role === 'wolf') === (g.winner === 'wolves'));
    view.innerHTML = `<div class="qmeta"><span>🐺 Werwolf vorbei</span></div>
      <div class="result ${won ? 'good' : 'bad'}"><div class="big">${g.winner === 'village' ? '🏡 Das Dorf gewinnt' : '🐺 Die Werwölfe gewinnen'}</div>
      ${g.my_role ? `<div class="sub">Du warst ${WW_ROLE[g.my_role]}${won ? ' · +500' : ''}</div>` : ''}</div>
      <ul>${g.roles.map((r) => `<li class="${r.name === you.name ? 'me' : ''}"><span style="flex:1">${r.alive ? '' : '💀 '}${esc(r.name)}</span><b>${WW_ICON[r.role]} ${WW_ROLE[r.role]}</b></li>`).join('')}</ul>`;
    return;
  }
  const timed = ['night', 'witch', 'hunter', 'vote'].includes(g.phase);
  const head = `<div class="qmeta"><span>🐺 ${g.phase === 'night' || g.phase === 'witch' || g.phase === 'roles' ? `Nacht ${Math.max(1, g.night)}` : `Tag ${g.day || 1}`}</span>${timed ? '<span id="p-timer"></span>' : ''}</div>`;
  if (!g.playing) { view.innerHTML = `${head}<div class="turn-line">Du schaust zu.</div>`; return; }
  if (timed) {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
  }
  const r = g.my_role;
  const pack = r === 'wolf' && g.pack && g.pack.length ? `<div class="sub">Dein Rudel: ${esc(g.pack.join(', '))}</div>` : '';
  const checks = r === 'seer' && g.checks && g.checks.length
    ? `<div class="sub">${g.checks.map((c) => `${esc(c.name)}: ${c.wolf ? '🐺 Werwolf' : '✓ kein Werwolf'}`).join('<br>')}</div>` : '';
  const card = `<button id="ww-card" class="uc-word ww-card ${wwShow ? 'shown' : ''}" onclick="wwToggle()"><span class="hide">Antippen: deine Rolle</span>
    <span class="show">${WW_ICON[r]} ${WW_ROLE[r]}<small>${WW_TEXT[r]}</small>${pack}${checks}</span></button>`;
  const others = g.alive.filter((p) => p.id !== g.me);
  let body = '';
  if (!g.my_alive && g.phase !== 'hunter') {
    body = '<div class="result bad"><div class="big">💀 Du bist tot</div><div class="sub">Bitte nichts mehr verraten!</div></div>';
  } else if (g.phase === 'roles') {
    body = g.my_acted || g.seen_me ? '' : '<button class="wide" onclick="sendGame({seen:true}); this.disabled=true; this.textContent=\'Gleich wird es Nacht …\'">Verstanden</button>';
  } else if (g.phase === 'night') {
    if (r === 'wolf') {
      const votes = (g.wolf_votes || []).map((v) => `${esc(v.wolf)} → ${esc(v.target)}`).join(' · ');
      body = `<div class="qsmall">🐺 Wen holt das Rudel?</div>${wwButtons(others.filter((p) => !(g.pack || []).includes(p.name)), g.my_target, 'wwPick')}
        ${votes ? `<div class="status">${votes}</div>` : ''}`;
    } else if (r === 'seer' && !g.my_acted) {
      body = `<div class="qsmall">🔮 Wen willst du prüfen?</div>${wwButtons(others, null, 'wwPick')}`;
    } else if (r === 'seer') {
      const c = g.checks[g.checks.length - 1];
      body = `<div class="result ${c.wolf ? 'bad' : 'good'}"><div class="big">${esc(c.name)}</div><div class="sub">${c.wolf ? '🐺 ist ein Werwolf!' : '✓ ist kein Werwolf'}</div></div>`;
    } else if (!g.my_acted) {
      body = `<div class="qsmall">Wen verdächtigst du?</div><div class="status" style="text-align:left">Zählt nicht – nur damit alle gleich lang tippen.</div>${wwButtons(others, null, 'wwPick')}`;
    } else {
      body = '<div class="turn-line">Danke – warte auf den Morgen …</div>';
    }
  } else if (g.phase === 'witch') {
    if (r === 'witch' && !g.my_acted) {
      const victim = g.victim_name ? `Die Werwölfe haben <b>${esc(g.victim_name)}</b> gewählt.` : 'Die Werwölfe haben niemanden gewählt.';
      const heal = g.heal_left && g.victim_name && !g.healed ? `<button class="wide ok" onclick="sendGame({witch:'heal'})">💚 ${esc(g.victim_name)} heilen</button>` : (g.healed ? '<div class="status">💚 Geheilt</div>' : '');
      const poison = g.poison_left && !g.poisoned
        ? `<div class="qsmall" style="margin-top:12px">☠️ Vergiften?</div><div class="vote-list">${others.map((p) => `<button class="secondary" onclick="if(confirm('${esc(p.name)} vergiften?')) sendGame({witch:'poison', target:'${esc(p.id)}'})">${esc(p.name)}</button>`).join('')}</div>`
        : (g.poisoned ? `<div class="status">☠️ ${esc(g.poisoned)} vergiftet</div>` : '');
      body = `<div class="turn-line">🧪 ${victim}</div>${heal}${poison}<button class="wide" onclick="sendGame({witch:'done'})">Fertig</button>`;
    } else if (!g.my_acted) {
      body = '<div class="turn-line">Die Nacht geht zu Ende …</div><button class="wide" onclick="sendGame({done:true})">Weiter</button>';
    } else {
      body = '<div class="turn-line">Warte auf den Morgen …</div>';
    }
  } else if (g.phase === 'hunter') {
    body = g.i_am_hunter
      ? `<div class="qsmall">🏹 Du stirbst – wen nimmst du mit?</div>${wwButtons(g.alive, null, 'wwPick')}`
      : '<div class="turn-line">🏹 Der Jäger wählt, wen er mitnimmt …</div>';
  } else if (g.phase === 'vote') {
    body = `<div class="qsmall">Wer soll gehen?</div>${wwButtons(others, g.my_vote, 'wwPick')}`;
  } else if (g.phase === 'dawn' || g.phase === 'day') {
    const d = (g.recent || []).map((x) => `${esc(x.name)} (${WW_ROLE[x.role]})`).join(', ');
    body = `<div class="turn-line">${d ? `💀 ${d}` : 'Niemand ist gestorben'}</div>${g.phase === 'day' ? '<div class="status">Diskutiert am Tisch – gleich wird abgestimmt.</div>' : ''}`;
  } else {
    const v = g.verdict || {};
    body = `<div class="turn-line">${v.out ? `<b>${esc(v.out.name)}</b> muss gehen – war ${WW_ROLE[v.out.role]}` : 'Niemand muss gehen'}</div>`;
  }
  view.innerHTML = `${head}${card}${timed ? '<div class="ptbar"><div id="p-tbar"></div></div>' : ''}${body}`;
  tickTimer();
}

