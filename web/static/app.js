/* AI RJ web demo: the browser is the radio.
 *
 * It plays the songs and runs the show loop (a port of phase4.py / OnAir.kt): for each song, the backend's program
 * director picks the moment (talk break, drop-in, station ID, straight) and the backend writes and voices the RJ's
 * lines; this file mixes them in with Web Audio, sample-accurately. Each song's moments are prepared while the song
 * before it plays ("one ahead"). Jump mode skips to just before each moment.
 */
(() => {
  "use strict";
  const API = (window.RJ_API || "").replace(/\/$/, "");

  // Mix and timing, as on the PC and the phone (phase3.py / phase4.py / OnAir.kt).
  // The browser mixes the audio itself, so the dip can be deeper than the PC's (which dips Spotify's volume to 80%):
  // the first demo listen found the RJ too quiet against the music.
  const DUCK = 0.42;             // music under the RJ (fraction of full, about -7.5 dB)
  const LIGHT_DUCK = 0.62;       // ...when nobody's singing under him
  const VOICE_GAIN = 1.6;        // the RJ's level (a limiter on the output keeps it from distorting)
  const DIP_S = 0.6;             // music dips this long before he starts
  const RISE_S = 1.5;            // ...and comes back up over this long after him
  const HOLD_S = 0.5;            // the next song stays dipped this long after his last word
  const OVERLAP_S = 2.5;         // normal link: the next song starts this long before he finishes...
  const SWELL_FROM = 0.3, SWELL_S = 3.5;  // ...at this level, rising to full over this long
  const IDENT_OVER_A_S = 3.5;    // spoken station ID: starts this long before the song ends
  const JINGLE_OVER_A_S = 1.5, JINGLE_OVERLAP_S = 1.0;
  const JINGLE_EVERY = 2;        // one station ID in this many is a jingle
  const LOOKAHEAD_S = 2.5;       // moments are scheduled this close to their start
  const JUMP_LEAD_S = 8, JUMP_AFTER_S = 8, JUMP_STRAIGHT_S = 12;
  const HOST_INITIAL = { rock: "M", pop: "R", hiphop: "B" };
  const HOST_COLOR = { rock: "#ffb547", pop: "#ff5fae", hiphop: "#47e0a1" };
  const KIND_LABEL = { talk_break: "Talk break", drop_in: "Drop-in", station_id: "Station ID", straight: "Straight into the next song" };
  const LENGTH_LABEL = { one_liner: "one-liner", short: "short", standard: "standard", long: "long" };
  const ENTRY_LABEL = { over_end: "over the end", outro: "over the outro", cold: "cold, after the song" };

  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const mmss = (s) => { s = Math.max(0, s || 0); return `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`; };

  const S = {
    hosts: [], songs: {}, order: [], host: "pop", mode: "normal",
    running: false, sid: null, idents: [], jingles: [], idCount: 0,
    i: -1, cur: null, next: null, plans: [], busy: false, holdUntil: 0,
    timers: [], sources: [], voiceNow: null, warm: null, paused: false,
    gen: 0,  // bumped when the visitor changes song: audio still loading for the old one is dropped
  };
  const SUPERSEDED = "superseded";
  // The playlist is circular: a show slot (0, 1, 2, ...) keeps counting past the end, and slot k plays song
  // k mod n. Each lap gets its own decisions and lines, so a replay isn't a rerun.
  const N = () => S.order.length;
  const idAt = (slot) => S.order[((slot % N()) + N()) % N()];
  const upcoming = (slot, k = N() - 1) => Array.from({ length: Math.max(0, k) }, (_, j) => idAt(slot + 1 + j));

  // ── Backend ──────────────────────────────────────────────────────────────
  async function api(path, body) {
    const res = await fetch(API + path, body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    if (!res.ok) {
      let msg = `${res.status}`;
      try { msg = (await res.json()).detail || msg; } catch (_) { /* not JSON */ }
      throw new Error(msg);
    }
    return res.json();
  }

  // ── Audio ────────────────────────────────────────────────────────────────
  let ctx, musicBus, voiceBus;
  function audio() {
    if (ctx) return;
    ctx = new (window.AudioContext || window.webkitAudioContext)();
    // master -> limiter -> speakers: a louder voice over the music never clips.
    const limiter = ctx.createDynamicsCompressor();
    limiter.threshold.value = -3; limiter.knee.value = 3; limiter.ratio.value = 20;
    limiter.attack.value = 0.003; limiter.release.value = 0.15;
    limiter.connect(ctx.destination);
    const master = ctx.createGain(); master.connect(limiter);
    musicBus = ctx.createGain(); musicBus.connect(master);
    voiceBus = ctx.createGain(); voiceBus.gain.value = VOICE_GAIN; voiceBus.connect(master);
  }
  const buffers = new Map();  // url -> Promise<AudioBuffer>
  function load(url) {
    if (!buffers.has(url)) {
      buffers.set(url, fetch(API + url).then((r) => { if (!r.ok) throw new Error(`audio ${r.status}`); return r.arrayBuffer(); })
        .then((b) => ctx.decodeAudioData(b)).catch((e) => { buffers.delete(url); throw e; }));
    }
    return buffers.get(url);
  }
  function forget(url) { buffers.delete(url); }
  const now = () => ctx.currentTime;
  // Run fn once the audio clock reaches t (checked every tick). On the audio clock, not wall time, so nothing
  // fires while the show is paused.
  function later(t, fn) { S.timers.push({ t, fn }); }
  function runDue() {
    const t = now();
    const due = S.timers.filter((x) => x.t <= t);
    if (!due.length) return;
    S.timers = S.timers.filter((x) => x.t > t);
    for (const x of due.sort((a, b) => a.t - b.t)) { if (!S.running) return; x.fn(); }
  }
  // The music bus: dip to [level] before [t], or rise back to full from [t]. Dips and rises are scheduled ahead,
  // so the level they start from is the one we last scheduled (lastLevel), not the bus's current value.
  let lastLevel = 1;
  function dip(level, t) {
    const g = musicBus.gain;
    const from = Math.max(now(), t - DIP_S);
    g.cancelScheduledValues(from);
    g.setValueAtTime(lastLevel, from);
    g.linearRampToValueAtTime(level, Math.max(t, from + 0.05));
    lastLevel = level;
  }
  function rise(t, seconds = RISE_S, from = null) {
    const g = musicBus.gain;
    t = Math.max(t, now());
    g.cancelScheduledValues(t);
    g.setValueAtTime(from ?? lastLevel, t);
    g.linearRampToValueAtTime(1, t + seconds);
    lastLevel = 1;
  }

  // ── Songs ────────────────────────────────────────────────────────────────
  async function startSong(idx, t, offset = 0) {
    const song = S.songs[idAt(idx)];
    const gen = S.gen;
    const buffer = await load(song.url);
    if (gen !== S.gen || !S.running) throw new Error(SUPERSEDED);
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(musicBus);
    const at = Math.max(t, now() + 0.02);
    src.start(at, offset);
    S.sources.push(src);
    const player = { idx, id: song.id, src, startAt: at - offset, dur: buffer.duration, scheduled: {} };
    later(at, () => becomeCurrent(player));
    return player;
  }
  function position(p) { return now() - p.startAt; }

  function becomeCurrent(player) {
    if (!S.running) return;
    const old = S.cur;
    S.cur = player;
    S.next = null;
    S.i = player.idx;
    if (old && old !== player) {
      later(old.startAt + old.dur + 0.5, () => { try { old.src.stop(); } catch (_) {} forget(S.songs[old.id].url); });
    }
    const song = S.songs[player.id];
    $("nowLabel").textContent = `Song ${(player.idx % N()) + 1} of ${N()}`;
    $("nowTitle").textContent = song.title;
    $("nowArtist").textContent = song.artist + (song.featuring.length ? ` feat. ${song.featuring.join(", ")}` : "") + ` · ${song.year}`;
    $("artLetter").textContent = song.title.replace(/[^A-Za-z0-9]/g, "").charAt(0) || "♪";
    $("art").classList.add("spin");
    const nxt = S.songs[idAt(player.idx + 1)];
    $("nextUp").textContent = `Next: ${nxt.title} · ${nxt.artist}`;
    renderPlaylist();
    renderMarks();
    renderNotes();
    updateNav();
    load(nxt.url).catch(() => {});  // have the next song decoded before it's needed
    pump();
  }

  // ── Preparing moments (sequential: the director's memory and the voice go one at a time) ──
  function played(idx) { const from = Math.max(0, idx - 3); return Array.from({ length: idx - from }, (_, j) => idAt(from + j)); }
  function remaining() { return S.cur ? Math.max(0, S.cur.startAt + S.cur.dur - now()) : 0; }

  async function prepare(idx) {
    const id = idAt(idx);
    const nextId = idAt(idx + 1);
    const ahead = S.cur && idx > S.cur.idx;
    const lead = ahead ? remaining() : 0;  // seconds until this song starts
    const plan = { idx, id, status: "deciding", ahead, t0: performance.now() };
    S.plans[idx] = plan;
    renderNotes();
    try {
      const brief = await api(`/api/show/${S.sid}/decide`, { song_id: id, queue: upcoming(idx), progress: -lead });
      plan.brief = brief;
      plan.status = "preparing";
      renderNotes();
      const common = { song_id: id, after_id: nextId, played: played(idx), after_ids: upcoming(idx) };
      if (brief.kind === "drop_in") {
        const d = await api(`/api/show/${S.sid}/drop_in`, { ...common, progress: -lead, length: brief.length || "short", angle: brief.angle });
        if (d.drop_in) plan.drop = d;
        else { plan.dropFailed = d.reason; brief.kind = "talk_break"; brief.angle = null; brief.entry = "over_end"; }
      }
      if (brief.extra && (brief.kind === "talk_break" || brief.kind === "station_id")) {
        const x = await api(`/api/show/${S.sid}/drop_in`, { ...common, progress: -lead, length: brief.extra.length, angle: brief.extra.angle, before_break: true });
        if (x.drop_in) plan.extra = x;
      }
      if (brief.kind === "talk_break") {
        if (nextId) {
          const endsIn = lead + S.songs[id].duration;
          plan.talk = await api(`/api/show/${S.sid}/talk_break`, {
            song_id: id, ends_in: endsIn, length: brief.length || "standard", angle: brief.angle, entry: brief.entry || "over_end",
            upcoming_id: nextId, played: played(idx), after_ids: upcoming(idx + 1, N() - 2),
          });
        } else brief.kind = "station_id";
      }
      if (brief.kind === "station_id") {
        const n = S.idCount++;
        const useJingle = S.jingles.length && n % JINGLE_EVERY === JINGLE_EVERY - 1;
        plan.ident = useJingle ? { ...S.jingles[Math.floor(n / JINGLE_EVERY) % S.jingles.length], jingle: true }
          : { ...S.idents[n % S.idents.length] };
      }
      // Decode the voice clips now, so they start on time.
      await Promise.all([plan.drop, plan.extra, plan.talk, plan.ident].filter(Boolean).map((c) => load(c.url)));
      plan.readyIn = (performance.now() - plan.t0) / 1000;
      plan.status = "ready";
    } catch (e) {
      plan.status = "failed";
      plan.error = e.message;
    }
    renderNotes();
    if (S.cur && S.cur.idx === idx) renderMarks();
  }

  async function pump() {
    if (!S.running || S.busy) return;
    const base = S.cur ? S.cur.idx : Math.max(0, S.i);
    for (const idx of [base, base + 1]) {
      if (S.plans[idx]) continue;
      if (idx === base + 1 && S.plans[base]?.status !== "ready" && S.plans[base]?.status !== "failed") return;
      S.busy = true;
      try { await prepare(idx); } finally { S.busy = false; }
      return pump();
    }
  }

  // ── The RJ on air ────────────────────────────────────────────────────────
  async function speak(clip, t, line, duckLevel) {
    const gen = S.gen;
    const buffer = await load(clip.url);
    if (gen !== S.gen || !S.running) throw new Error(SUPERSEDED);
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(voiceBus);
    const at = Math.max(t, now() + 0.05);
    if (duckLevel < 1) dip(duckLevel, at);
    src.start(at);
    S.sources.push(src);
    const end = at + buffer.duration;
    const live = { src, end, line };
    later(at, () => { S.voiceNow = live; onAir(true, line); });
    later(end, () => { if (S.voiceNow === live) { S.voiceNow = null; onAir(false); } });
    return live;
  }
  function onAir(on, line) {
    $("onAir").classList.toggle("live", on);
    $("caption").classList.toggle("live", on);
    $("skipBtn").hidden = !on;
    if (on) {
      const h = S.hosts.find((x) => x.key === S.host);
      $("captionWho").textContent = line.startsWith("[jingle") ? "Station jingle" : `${h.name} · on air`;
      $("captionLine").textContent = line.startsWith("[jingle") ? `♪ ${h.station} jingle` : line;
    } else {
      $("captionWho").textContent = "";
      $("captionLine").textContent = S.running ? "…" : "The RJ's lines show up here as he says them.";
    }
  }

  async function runDropIn(player, d, key) {
    player.scheduled[key] = true;
    player.voiceUntil = Infinity;  // no nudge from just before he comes in until he's done
    const t = player.startAt + d.start_seconds;
    const live = await speak(d, t, d.line, d.instrumental ? LIGHT_DUCK : DUCK);
    player.voiceUntil = live.end;
    rise(live.end, RISE_S);
    const plan = S.plans[player.idx];
    (plan.aired ||= []).push({ line: d.line, what: key === "extra" ? "Drop-in (extra)" : "Drop-in", at: d.start_seconds, light: d.instrumental });
    later(live.end, renderNotes);
    if (S.mode === "jump" && key === "drop" && plan.brief.kind === "drop_in") {
      later(live.end + JUMP_AFTER_S, () => { if (S.cur === player && !player.scheduled.ending) jumpToNext(player); });
    }
  }

  async function runEnding(player, plan) {
    player.scheduled.ending = true;
    const endAt = player.startAt + player.dur;
    const nextIdx = player.idx + 1;
    const kind = plan?.status === "ready" ? plan.brief.kind : "straight";
    if (plan && plan.status !== "ready") (plan.aired ||= []).push({ what: "Not ready in time: straight into the next song" });

    if (kind === "talk_break" && plan.talk) {
      const tb = plan.talk;
      const t = endAt - tb.start_before_end;
      const live = await speak(tb, t, tb.line, tb.duck || DUCK);
      (plan.aired ||= []).push({ line: tb.line, what: "Talk break", landing: tb.landing, light: !!tb.duck });
      if (!tb.pause_song_a) {
        // Song A plays out, song B starts by itself under him: his last word lands as its vocals start.
        S.next = await startSong(nextIdx, endAt);
        rise(Math.max(live.end + HOLD_S, endAt));
        S.next.hold = (tb.intro || 3) + 5;  // jump mode: let its vocals come in before skipping ahead in it
      } else if (live.end - (tb.overlap ?? OVERLAP_S) <= endAt) {
        rise(live.end);
        S.next = await startSong(nextIdx, endAt);
      } else {
        // Song A ends under him; song B comes in under his last words and swells up.
        const bStart = live.end - (tb.overlap ?? OVERLAP_S);
        rise(bStart, SWELL_S, SWELL_FROM);
        S.next = await startSong(nextIdx, bStart);
        S.next.hold = 8;
      }
    } else if (kind === "station_id" && plan.ident) {
      const c = plan.ident;
      if (c.jingle) {
        const t = endAt - JINGLE_OVER_A_S;
        const live = await speak(c, t, c.name || "[jingle]", DUCK);
        (plan.aired ||= []).push({ what: "Station jingle" });
        const bStart = Math.max(endAt, live.end - JINGLE_OVERLAP_S);
        rise(bStart, SWELL_S, SWELL_FROM);
        S.next = await startSong(nextIdx, bStart);
      } else {
        const t = endAt - IDENT_OVER_A_S;
        const live = await speak(c, t, c.line, DUCK);
        (plan.aired ||= []).push({ line: c.line, what: "Station ID" });
        rise(Math.max(live.end + HOLD_S, endAt));
        S.next = await startSong(nextIdx, endAt);
      }
    } else {
      S.next = await startSong(nextIdx, endAt);
    }
    renderNotes();
  }

  // The show's first words, made ahead: he says hello before the first song, which starts under him so his last
  // word lands as its vocals come in (or, if it sings straight away, right after him).
  async function runIntro(c) {
    const live = await speak(c, now() + 0.15, c.line, DUCK);
    (S.plans[0].aired ||= []).push({ line: c.line, what: "Intro, before the song" });
    const songAt = c.intro ? Math.max(live.end - c.intro, now() + 0.15) : live.end + 0.1;
    S.next = await startSong(0, songAt);
    rise(Math.max(live.end + HOLD_S, songAt));
    renderNotes();
  }

  function quiet(e) { if (e.message !== SUPERSEDED) console.error(e); }

  // Previous / next: cut the song and the RJ, start that song from the top. Its moments are reused if they're
  // already prepared, otherwise prepared as usual.
  function goTo(idx) {
    if (!S.running || idx < 0) return;
    S.gen++;
    S.timers = [];
    S.sources.forEach((s) => { try { s.stop(); } catch (_) {} });
    S.sources = [];
    S.voiceNow = null;
    S.cur = null;
    S.next = null;
    S.i = idx;
    musicBus.gain.cancelScheduledValues(0);
    musicBus.gain.setValueAtTime(1, now());
    lastLevel = 1;
    onAir(false);
    $("nudge").hidden = true;
    updateNav();
    if (S.paused) togglePause();
    startSong(idx, now() + 0.1).catch(quiet);
  }
  function updateNav() {
    $("prevBtn").disabled = !S.running || S.i <= 0;
    $("nextBtn").disabled = !S.running || S.i < 0;
  }

  function jumpToNext(player) {
    if (!S.running) return;
    player.scheduled.ending = true;
    try { player.src.stop(); } catch (_) {}
    rise(now(), 0.3);
    startSong(player.idx + 1, now() + 0.05).then((p) => { S.next = p; }, quiet);
  }

  async function seek(player, to) {
    if (to <= position(player) + 3 || to >= player.dur - 1) return;
    try { player.src.stop(); } catch (_) {}
    const buffer = await load(S.songs[player.id].url);
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(musicBus);
    const at = now() + 0.05;
    src.start(at, to);
    S.sources.push(src);
    player.src = src;
    player.startAt = at - to;
  }

  // ── The show loop: every 100 ms, schedule what's about to happen ────────
  function tick() {
    if (!S.running) return;
    runDue();
    if (!S.running || !S.cur) return;
    const p = S.cur;
    const pos = position(p);
    $("timeNow").textContent = mmss(pos);
    $("timeTotal").textContent = mmss(p.dur);
    $("progressFill").style.width = `${Math.min(100, (pos / p.dur) * 100)}%`;
    const plan = S.plans[p.idx];
    const ready = plan?.status === "ready";
    const endAt = p.startAt + p.dur;
    updateNudge(p, plan, ready, pos);
    if (S.next) return;  // the handover is already scheduled

    // Jump mode: once this song's moments are ready, skip to just before the next one.
    if (S.mode === "jump" && ready && pos >= (p.hold || 0) && !p.jumping) {
      let target = null;
      const j = (p.jumped ||= {});
      if (plan.extra && !p.scheduled.extra) { if (!j.extra) target = ["extra", plan.extra.start_seconds - JUMP_LEAD_S]; }
      else if (plan.drop && !p.scheduled.drop) { if (!j.drop) target = ["drop", plan.drop.start_seconds - JUMP_LEAD_S]; }
      else if (!p.scheduled.ending && !j.ending && !S.voiceNow && !(plan.drop && plan.brief.kind === "drop_in")) {
        const lead = plan.talk ? plan.talk.start_before_end : plan.ident ? (plan.ident.jingle ? JINGLE_OVER_A_S : IDENT_OVER_A_S) : JUMP_STRAIGHT_S - JUMP_LEAD_S;
        target = ["ending", p.dur - lead - JUMP_LEAD_S];
      }
      if (target) {
        j[target[0]] = true;
        p.jumping = true;
        seek(p, target[1]).finally(() => { p.jumping = false; });
        return;
      }
    }

    if (ready && plan.extra && !p.scheduled.extra && p.startAt + plan.extra.start_seconds - now() < LOOKAHEAD_S) {
      if (plan.extra.start_seconds > pos + 0.3) runDropIn(p, plan.extra, "extra").catch(quiet); else p.scheduled.extra = true;
    }
    if (ready && plan.drop && !p.scheduled.drop && p.startAt + plan.drop.start_seconds - now() < LOOKAHEAD_S) {
      if (plan.drop.start_seconds > pos + 0.3) runDropIn(p, plan.drop, "drop").catch(quiet); else p.scheduled.drop = true;
    }
    const lead = ready && plan.talk ? plan.talk.start_before_end : ready && plan.ident ? IDENT_OVER_A_S : 0;
    if (!p.scheduled.ending && endAt - lead - now() < LOOKAHEAD_S + 1) runEnding(p, plan).catch(quiet);
  }

  // Normal mode: once the RJ's next moment in this song is ready and still a while off, offer to skip to it.
  const NUDGE_MIN_S = 20;
  let nudgeTarget = null;
  function nextMoment(p, plan) {
    if (plan.extra && !p.scheduled.extra) return { at: plan.extra.start_seconds, what: "drop-in" };
    if (plan.drop && !p.scheduled.drop) return { at: plan.drop.start_seconds, what: "drop-in" };
    if (p.scheduled.ending) return null;
    if (!(plan.drop && plan.brief.kind === "drop_in")) {
      if (plan.talk) return { at: p.dur - plan.talk.start_before_end, what: "talk break" };
      if (plan.ident) return { at: p.dur - (plan.ident.jingle ? JINGLE_OVER_A_S : IDENT_OVER_A_S), what: plan.ident.jingle ? "jingle" : "station ID" };
    }
    // The RJ has nothing more in this song: offer the next one, so a visitor doesn't sit through the rest.
    return { at: p.dur, next: true };
  }
  function setNudge(id, text) { if ($(id).textContent !== text) $(id).textContent = text; }
  function updateNudge(p, plan, ready, pos) {
    const box = $("nudge");
    const m = S.mode === "normal" && !S.paused && ready && !S.voiceNow && !S.next && now() >= (p.voiceUntil || 0) && nextMoment(p, plan);
    if (!m || m.at - pos < NUDGE_MIN_S) { box.hidden = true; nudgeTarget = null; return; }
    nudgeTarget = { p, to: m.at - JUMP_LEAD_S, next: !!m.next };
    // Only the text changes; rebuilding the button every tick swallowed clicks.
    const who = S.hosts.find((h) => h.key === S.host)?.name || "The RJ";
    if (m.next) {
      setNudge("nudgeText", `Next song in ${mmss(m.at - pos)}: ${S.songs[idAt(p.idx + 1)].title}`);
      setNudge("nudgeSub", `Nothing more from ${who} in this one. Skip to the next song?`);
      setNudge("nudgeGo", "Next song ›");
    } else {
      setNudge("nudgeText", `${who}'s ${m.what} is ready, ${mmss(m.at - pos)} away`);
      setNudge("nudgeSub", "Don't want to wait? Jump to just before it.");
      setNudge("nudgeGo", "Jump to it ›");
    }
    box.hidden = false;
  }
  function takeNudge() {
    if (S.paused || !nudgeTarget || S.cur !== nudgeTarget.p) return;
    if (nudgeTarget.next) jumpToNext(nudgeTarget.p); else seek(nudgeTarget.p, nudgeTarget.to);
    $("nudge").hidden = true;
    nudgeTarget = null;
  }

  // ── Start / stop ─────────────────────────────────────────────────────────
  async function startShow() {
    audio();
    if (ctx.state === "suspended") await ctx.resume();
    $("startBtn").disabled = true;
    try {
      if (S.warm) {
        const slow = setTimeout(() => { $("warmup").hidden = false; }, 400);
        await S.warm.catch(() => {});
        clearTimeout(slow);
      }
      const offset = -new Date().getTimezoneOffset();
      const show = await api("/api/show", { host: S.host, utc_offset_min: offset, first_song_id: idAt(0) });
      Object.assign(S, { sid: show.sid, idents: show.idents, jingles: show.jingles, idCount: 0, plans: [], i: -1, cur: null, next: null,
        busy: false, holdUntil: 0, timers: [], sources: [], running: true });
      $("warmup").hidden = true;
      musicBus.gain.cancelScheduledValues(0);
      musicBus.gain.setValueAtTime(1, now());
      lastLevel = 1;
      setRunning(true);
      pump();  // the first song's decision while it starts playing
      if (show.intro) await runIntro(show.intro);
      else await startSong(0, now() + 0.1);
    } catch (e) {
      $("warmup").hidden = true;
      setRunning(false);
      showError(e.message);
    } finally {
      $("startBtn").disabled = false;
    }
  }

  function stopShow(reset = true) {
    S.running = false;
    S.timers = [];
    if (S.paused) { S.paused = false; ctx.resume(); setPaused(false); }
    S.sources.forEach((s) => { try { s.stop(); } catch (_) {} });
    S.sources = [];
    S.voiceNow = null;
    if (musicBus) { musicBus.gain.cancelScheduledValues(0); musicBus.gain.value = 1; lastLevel = 1; }
    onAir(false);
    $("nudge").hidden = true;
    $("art").classList.remove("spin");
    setRunning(false);
    if (reset) {
      $("nowLabel").textContent = "Stopped";
      $("progressFill").style.width = "0";
      $("progressMarks").innerHTML = "";
    }
  }

  function skipRJ() {
    const v = S.voiceNow;
    if (!v) return;
    try { v.src.stop(); } catch (_) {}
    S.voiceNow = null;
    if (S.cur && S.cur.voiceUntil > now()) S.cur.voiceUntil = now();  // he's done: the prompts can come back
    onAir(false);
    rise(now(), 0.4);
    // A normal link waiting for him to finish: bring the next song in now.
    if (S.next && S.next.startAt > now() + 0.3 && (S.cur || S.next.idx === 0)) {
      try { S.next.src.stop(); } catch (_) {}
      const idx = S.next.idx;
      S.next = null;
      startSong(idx, now() + 0.05).then((p) => { S.next = p; }, quiet);
    }
  }

  // Pause freezes the audio clock: the songs, the RJ and every scheduled moment stop together and pick up
  // exactly where they were.
  async function togglePause() {
    if (!S.running) return;
    $("pauseBtn").disabled = true;
    try {
      if (S.paused) { await ctx.resume(); S.paused = false; } else { await ctx.suspend(); S.paused = true; }
    } finally { $("pauseBtn").disabled = !S.running; }
    setPaused(S.paused);
  }
  function setPaused(on) {
    $("pauseBtn").textContent = on ? "Resume" : "Pause";
    $("art").classList.toggle("spin", !on && S.running && !!S.cur);
    if (on) $("nudge").hidden = true;
    $("nowLabel").textContent = on ? "Paused" : S.cur ? `Song ${(S.cur.idx % N()) + 1} of ${N()}` : $("nowLabel").textContent;
  }
  function setRunning(on) {
    $("pauseBtn").disabled = !on;
    updateNav();
    if (!on) $("pauseBtn").textContent = "Pause";
    const b = $("startBtn");
    b.textContent = on ? "Stop" : "Start the show";
    b.classList.toggle("stop", on);
    document.querySelectorAll(".host").forEach((h) => { h.disabled = on; });
    $("shuffleBtn").disabled = on;
    $("playlist").classList.toggle("locked", on);
    $("playlistHint").textContent = on ? "The playlist is locked while the show is on. Stop it to reorder." : "Drag to reorder. The RJ works with whatever order you pick.";
    if (sortable) sortable.option("disabled", on);
  }

  function showError(msg) {
    const list = $("notes");
    list.querySelector(".empty")?.remove();
    list.prepend(el("div", "note sys err", esc(msg)));
  }

  // ── Rendering ────────────────────────────────────────────────────────────
  function renderHosts() {
    const box = $("hosts");
    box.innerHTML = "";
    for (const h of S.hosts) {
      const b = el("button", `host${h.key === S.host ? " active" : ""}`);
      b.type = "button";
      b.setAttribute("role", "radio");
      b.setAttribute("aria-checked", h.key === S.host);
      b.style.setProperty("--h", HOST_COLOR[h.key]);
      b.innerHTML = `<div class="avatar">${HOST_INITIAL[h.key]}</div><div class="name">${esc(h.name)}</div>
        <div class="st">${esc(h.station)} ${esc(h.frequency)}</div><div class="fmt">${esc(h.format)}</div>`;
      b.onclick = () => { if (!S.running) { S.host = h.key; applyHost(); } };
      box.appendChild(b);
    }
  }
  function applyHost() {
    const h = S.hosts.find((x) => x.key === S.host);
    document.body.dataset.host = S.host;
    $("stationName").textContent = h.station;
    $("stationFreq").textContent = h.frequency;
    renderHosts();
  }

  const GRIP = '<svg viewBox="0 0 16 16"><circle cx="5" cy="3" r="1.3"/><circle cx="11" cy="3" r="1.3"/><circle cx="5" cy="8" r="1.3"/><circle cx="11" cy="8" r="1.3"/><circle cx="5" cy="13" r="1.3"/><circle cx="11" cy="13" r="1.3"/></svg>';
  const PLAYLIST_ROWS = 10;  // rows shown before the list scrolls
  function renderPlaylist() {
    const list = $("playlist");
    const scrolled = list.scrollTop;  // re-rendering empties the list, which would jump it back to the top
    list.innerHTML = "";
    S.order.forEach((id, idx) => {
      const s = S.songs[id];
      const li = el("li", "song");
      li.dataset.id = id;
      const at = S.cur ? S.cur.idx % N() : -1;
      const playing = S.running && at === idx;
      if (playing) li.classList.add("playing");
      if (S.running && idx < at) li.classList.add("done");
      li.innerHTML = `<span class="grip" aria-hidden="true">${GRIP}</span>
        <span class="num">${playing ? '<span class="eq"><i></i><i></i><i></i></span>' : idx + 1}</span>
        <span class="meta"><div class="t">${esc(s.title)}</div><div class="a">${esc(s.artist)} · ${esc(s.year)}</div></span>
        <span class="d">${mmss(s.duration)}</span>`;
      list.appendChild(li);
    });
    const rows = list.children;
    list.style.maxHeight = rows.length > PLAYLIST_ROWS
      ? `${rows[PLAYLIST_ROWS - 1].offsetTop + rows[PLAYLIST_ROWS - 1].offsetHeight}px` : "";
    list.scrollTop = scrolled;
    const now = list.querySelector(".playing");  // keep the playing song in view
    if (now && (now.offsetTop < list.scrollTop || now.offsetTop + now.offsetHeight > list.scrollTop + list.clientHeight)) {
      list.scrollTo({ top: now.offsetTop - (list.clientHeight - now.offsetHeight) / 2, behavior: "smooth" });
    }
  }

  function renderMarks() {
    const box = $("progressMarks");
    box.innerHTML = "";
    const p = S.cur;
    const plan = p && S.plans[p.idx];
    if (!p || plan?.status !== "ready") return;
    const pct = (s) => `${Math.max(0, Math.min(100, (s / p.dur) * 100))}%`;
    for (const d of [plan.extra, plan.drop].filter(Boolean)) {
      const m = el("div", "mark");
      m.style.left = pct(d.start_seconds);
      m.title = `Drop-in at ${mmss(d.start_seconds)}`;
      box.appendChild(m);
    }
    const lead = plan.talk ? plan.talk.start_before_end : plan.ident ? (plan.ident.jingle ? JINGLE_OVER_A_S : IDENT_OVER_A_S) : 0;
    if (lead) {
      const band = el("div", "mark-band");
      band.style.left = pct(p.dur - lead);
      band.style.right = "0";
      band.title = plan.talk ? "Talk break" : "Station ID";
      box.appendChild(band);
    }
  }

  function noteFor(plan) {
    const s = S.songs[plan.id];
    const n = el("div", `note${S.cur && S.cur.idx === plan.idx ? " current" : ""}`);
    const b = plan.brief;
    let html = `<div class="note-song"><span>${esc(s.title)} <span style="color:var(--muted);font-weight:500">· ${esc(s.artist)}</span></span>
      <span class="when">Song ${plan.idx + 1}</span></div>`;
    if (plan.status === "deciding") html += `<div class="chips"><span class="chip wait">The director is deciding…</span></div>`;
    if (plan.status === "failed") html += `<div class="chips"><span class="chip err">Couldn't prepare: ${esc(plan.error)}</span></div>`;
    if (b) {
      const chips = [`<span class="chip kind">${KIND_LABEL[b.kind] || b.kind}</span>`];
      if (b.length && (b.kind === "talk_break" || b.kind === "drop_in")) chips.push(`<span class="chip">${LENGTH_LABEL[b.length] || b.length}</span>`);
      if (b.kind === "talk_break" && b.entry && b.entry !== "over_end") chips.push(`<span class="chip">${ENTRY_LABEL[b.entry]}</span>`);
      if (plan.extra) chips.push(`<span class="chip">+ a drop-in earlier in the song</span>`);
      if (plan.talk?.landing) chips.push(`<span class="chip">${esc(plan.talk.landing)}</span>`);
      if (plan.talk?.duck || plan.drop?.instrumental) chips.push(`<span class="chip">light dip: no singing under him</span>`);
      if (plan.status === "preparing") chips.push(`<span class="chip wait">Writing and voicing…</span>`);
      if (plan.status === "ready" && plan.ahead) chips.push(`<span class="chip good">prepared during the song before</span>`);
      if (plan.status === "ready" && plan.readyIn >= 1) chips.push(`<span class="chip">ready in ${plan.readyIn.toFixed(0)}s</span>`);
      html += `<div class="chips">${chips.join("")}</div>`;
      const angle = b.angle || plan.brief.extra?.angle;
      if (angle) html += `<div class="angle">“${esc(angle)}”</div>`;
      if (plan.dropFailed) html += `<div class="why">No good drop-in spot (${esc(plan.dropFailed)}), so a talk break instead.</div>`;
      if (b.why) html += `<div class="why">${esc(b.why)}</div>`;
    }
    for (const a of plan.aired || []) {
      if (a.line) html += `<div class="said"><span class="lbl">${esc(a.what)}${a.at != null ? ` at ${mmss(a.at)}` : ""}</span>${esc(a.line)}</div>`;
      else html += `<div class="said"><span class="lbl">${esc(a.what)}</span></div>`;
    }
    n.innerHTML = html;
    return n;
  }
  function renderNotes() {
    const list = $("notes");
    const playing = S.cur ? S.cur.idx : -1;  // the next song is prepared early, but its note shows when it starts
    const plans = S.plans.filter((p) => p && p.idx <= playing);
    if (!plans.length) return;
    list.innerHTML = "";
    for (const plan of plans.slice(-3).reverse()) list.appendChild(noteFor(plan));  // the latest 3 songs
  }

  // ── Setup ────────────────────────────────────────────────────────────────
  let sortable = null;
  function shuffle() {
    const a = S.order;
    for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
    renderPlaylist();
  }

  async function init() {
    document.querySelectorAll(".seg").forEach((b) => {
      b.onclick = () => {
        S.mode = b.dataset.mode;
        document.querySelectorAll(".seg").forEach((x) => { x.classList.toggle("active", x === b); x.setAttribute("aria-checked", x === b); });
        $("modeHelp").textContent = S.mode === "jump"
          ? "Jump skips ahead to just before each RJ moment, so you hear the whole show in a few minutes."
          : "Normal plays the show as it would air.";
      };
    });
    $("startBtn").onclick = () => (S.running ? stopShow() : startShow());
    $("skipBtn").onclick = skipRJ;
    $("pauseBtn").onclick = togglePause;
    $("prevBtn").onclick = () => goTo(S.i - 1);
    $("nextBtn").onclick = () => goTo(S.i + 1);
    $("nudge").onclick = takeNudge;
    $("shuffleBtn").onclick = shuffle;
    $("howBtn").onclick = () => $("howDialog").showModal();
    $("howDialog").onclick = (e) => {  // a click on the backdrop (outside the box) closes it
      const r = e.currentTarget.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) e.currentTarget.close();
    };
    S.warm = api("/api/warm", {});  // wake the server and load the voice while the visitor looks around
    try {
      const [hostList, songs] = await Promise.all([api("/api/hosts"), api("/api/songs")]);
      S.hosts = hostList;
      for (const s of songs) S.songs[s.id] = s;
      S.order = songs.map((s) => s.id);
      shuffle();
      applyHost();
      sortable = Sortable.create($("playlist"), {
        animation: 160, handle: ".song", ghostClass: "ghost", chosenClass: "chosen", delay: 120, delayOnTouchOnly: true,
        onEnd: () => { S.order = [...$("playlist").children].map((li) => li.dataset.id); renderPlaylist(); },
      });
    } catch (e) {
      showError(`Couldn't reach the station (${e.message}). Please reload in a moment.`);
    }
    setInterval(tick, 100);
  }
  init();
})();
