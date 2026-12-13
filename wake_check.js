const mineflayer = require('mineflayer');

const CONFIG = {
  host: (process.env.MC_HOST || 'Steller.mcsh.gg').trim(),
  port: Number(process.env.MC_PORT || 25565),
  version: (process.env.MC_VERSION || '1.21.11').trim(),
  username: (process.env.BOT_USERNAME || 'StellerKeeper').trim(),
  authmePassword: (process.env.AUTHME_PASSWORD || '').trim(),
  stayMs: 45000,   // Hold server awake for 45s, then exit cleanly before next 1-min slot
  maxRunMs: 52000, // Hard stop so slots never overlap
};

let bot = null;
let antiAfkTimer = null;
let stayTimer = null;
let hardStopTimer = null;
let finished = false;
let lastAuthSent = 0;

function finish(message) {
  if (finished) return;
  finished = true;
  console.log(message);

  if (antiAfkTimer) clearInterval(antiAfkTimer);
  if (stayTimer) clearTimeout(stayTimer);
  if (hardStopTimer) clearTimeout(hardStopTimer);

  if (bot) {
    try {
      bot.removeAllListeners();
      bot.end();
    } catch {}
    bot = null;
  }

  // Always exit 0 so GitHub doesn't spam failure emails while server is waking
  setTimeout(() => process.exit(0), 500);
}

function sendAuth(cmd) {
  const now = Date.now();
  if (now - lastAuthSent < 5000 || !bot || !bot.player) return;
  lastAuthSent = now;
  bot.chat(cmd);
}

hardStopTimer = setTimeout(() => {
  finish('[DONE] 1-minute slot complete. Passing off to next runner.');
}, CONFIG.maxRunMs);

console.log(`[CHECK] Connecting to ${CONFIG.host}:${CONFIG.port} as ${CONFIG.username} (${CONFIG.version})...`);

bot = mineflayer.createBot({
  host: CONFIG.host,
  port: CONFIG.port,
  username: CONFIG.username,
  version: CONFIG.version,
  auth: 'offline',
  viewDistance: 'tiny',
  checkTimeoutInterval: 30000,
});

bot.on('resourcePack', () => {
  try { bot.acceptResourcePack(); } catch {}
});

bot.once('spawn', () => {
  console.log(`[ONLINE] ${CONFIG.username} joined ${CONFIG.host}! Holding server awake for 45s...`);

  if (CONFIG.authmePassword) {
    setTimeout(() => sendAuth(`/login ${CONFIG.authmePassword}`), 2500);
  }

  antiAfkTimer = setInterval(() => {
    if (!bot || !bot.entity) return;
    bot.look(Math.random() * Math.PI * 2, 0, true).catch(() => {});
    bot.setControlState('jump', true);
    setTimeout(() => { if (bot) bot.setControlState('jump', false); }, 350);
  }, 15000);

  stayTimer = setTimeout(() => {
    finish('[HANDOFF] 45s hold complete — disconnecting cleanly for next 1-minute check.');
  }, CONFIG.stayMs);
});

bot.on('messagestr', (msg) => {
  if (!CONFIG.authmePassword) return;
  const lower = msg.toLowerCase();
  if (lower.includes('/register')) {
    sendAuth(`/register ${CONFIG.authmePassword} ${CONFIG.authmePassword}`);
  } else if (lower.includes('/login')) {
    sendAuth(`/login ${CONFIG.authmePassword}`);
  }
});

bot.on('kicked', (reason) => {
  const text = typeof reason === 'string' ? reason : JSON.stringify(reason);
  const lower = text.toLowerCase();
  if (lower.includes('starting') || lower.includes('sleep') || lower.includes('queue') || lower.includes('waking') || lower.includes('boot')) {
    finish('[WAKING/QUEUE] Wake signal sent — server is starting or in queue. Next 1-min slot will re-check.');
  } else {
    finish(`[KICKED] ${text.slice(0, 150)}`);
  }
});

bot.on('error', (err) => {
  finish(`[OFFLINE/ERROR] ${err.message} — next 1-min slot will check again.`);
});

bot.on('end', () => {
  finish('[DISCONNECTED] Connection closed.');
});

process.on('uncaughtException', (err) => finish(`[RECOVERED] ${err.message}`));
process.on('unhandledRejection', () => {});
