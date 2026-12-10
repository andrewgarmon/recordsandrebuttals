// Registers the /claude slash command in your server (a guild command, so it
// shows up at once and only there). Run once, and again if you change it:
//
//   DISCORD_APPLICATION_ID=... DISCORD_GUILD_ID=... DISCORD_BOT_TOKEN=... node register-commands.mjs
//
// Replaces this app's guild commands with the list below.

const { DISCORD_APPLICATION_ID: app, DISCORD_GUILD_ID: guild, DISCORD_BOT_TOKEN: token } = process.env;
if (!app || !guild || !token) {
  console.error("Set DISCORD_APPLICATION_ID, DISCORD_GUILD_ID and DISCORD_BOT_TOKEN.");
  process.exit(2);
}

const commands = [
  {
    name: "claude",
    description: "Talk to Claude about the Records & Rebuttals site, or have it change something",
    type: 1,
    contexts: [0], // servers only
    options: [
      {
        type: 3,
        name: "message",
        description: "Ask a question, float an idea, or say what to change",
        required: true,
        max_length: 1500,
      },
    ],
  },
];

const res = await fetch(`https://discord.com/api/v10/applications/${app}/guilds/${guild}/commands`, {
  method: "PUT",
  headers: { Authorization: `Bot ${token}`, "Content-Type": "application/json" },
  body: JSON.stringify(commands),
});
const text = await res.text();
if (!res.ok) {
  console.error(`Discord said ${res.status}: ${text}`);
  process.exit(1);
}
console.log(`Registered: ${JSON.parse(text).map((c) => `/${c.name}`).join(", ")}`);
