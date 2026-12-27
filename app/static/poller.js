// Én fælles takt for alt, der skal holdes frisk. Er siden skjult, hviler den, og fejler et kald igen og igen, spørges der sjældnere.
(() => {
  const jobs = [];
  let timer = 0;
  function plan() {
    clearTimeout(timer);
    const live = jobs.filter((j) => j.hidden || !document.hidden);
    if (live.length) timer = setTimeout(tick, Math.max(20, Math.min(...live.map((j) => j.next)) - performance.now()));
  }
  function tick() {
    const now = performance.now();
    for (const j of [...jobs]) {
      if (j.next > now + 10 || (document.hidden && !j.hidden)) continue;
      // Er det forrige kald ikke færdigt, springes turen over. Efter et minut regnes det for tabt.
      if (j.busy && now - j.busy < 60000) { j.next = now + j.ms; continue; }
      j.next = now + Math.min(j.ms * 2 ** j.fails, Math.max(j.ms, 60000));
      const bad = () => { j.fails = Math.min(j.fails + 1, 6); };
      try {
        const r = j.run();
        if (r?.then) {
          j.busy = now;
          r.then(() => { j.fails = 0; j.busy = 0; }, () => { bad(); j.busy = 0; });
        }
      } catch (err) { bad(); console.error(err); }
    }
    plan();
  }
  // hidden: opgaven skal også køre, mens siden er skjult. awake: filen henter selv, når siden bliver synlig igen,
  // så takten starter forfra i stedet for at spørge to gange. Giver en funktion tilbage, der stopper opgaven igen.
  window.__every = (run, ms, { hidden = false, awake = false } = {}) => {
    const job = { run, ms, hidden, awake, fails: 0, busy: 0, next: performance.now() + ms };
    jobs.push(job);
    plan();
    return () => { const i = jobs.indexOf(job); if (i >= 0) jobs.splice(i, 1); plan(); };
  };
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) for (const j of jobs) if (j.awake) { j.fails = 0; j.next = performance.now() + j.ms; }
    plan();
  });
  window.addEventListener('online', () => { for (const j of jobs) { j.fails = 0; j.next = Math.min(j.next, performance.now() + j.ms); } plan(); });
})();
