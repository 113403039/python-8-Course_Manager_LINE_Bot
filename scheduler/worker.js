// D1 contains only wake-up timestamps; all personal data stays in Neon.
export default {
  async fetch(request, env) {
    if (!env.CALENDAR_CRON_SECRET || request.method !== "POST" ||
        request.headers.get("Authorization") !== "Bearer " + env.CALENDAR_CRON_SECRET) {
      return new Response("", { status: 403 });
    }
    const { at } = await request.json();
    if (!Number.isSafeInteger(at) || at < 1) return new Response("", { status: 400 });
    await env.CLOCK.prepare("INSERT OR IGNORE INTO wakes(at) VALUES (?)").bind(at).run();
    return new Response(null, { status: 204 });
  },
  async scheduled(event, env) {
    if (!env.CALENDAR_CRON_SECRET) return;
    const now = Math.floor(event.scheduledTime / 1000);
    const due = await env.CLOCK.prepare("SELECT at FROM wakes WHERE at<=? ORDER BY at LIMIT 1").bind(now).first();
    // Hourly reconciliation also recovers if Render restarted before registering a wakeup.
    if (!due && new Date(event.scheduledTime).getUTCMinutes() !== 0) return;
    for (let n = 0; n < 4; n++) {
      const r = await fetch(env.TICK_URL, { method: "POST",
        headers: { Authorization: "Bearer " + env.CALENDAR_CRON_SECRET } });
      if (!r.ok) throw new Error("Render tick: " + r.status);
      const { next } = await r.json();
      if (next) await env.CLOCK.prepare("INSERT OR IGNORE INTO wakes(at) VALUES (?)").bind(next).run();
      if (!next || next > now) {
        if (due) await env.CLOCK.prepare("DELETE FROM wakes WHERE at=?").bind(due.at).run();
        break;
      }
    }
  }
};
