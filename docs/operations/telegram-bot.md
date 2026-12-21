# Link an existing Telegram bot

## You need

- Bot token (BotFather)
- Bot link: `https://t.me/<bot_username>`
- Public HTTPS host of the campaigns API
- Nothing else for the webhook secret: it is generated on migrate

## Steps

1. **Token:** OAN Messaging Settings -> Telegram -> Bot Token. (Deploy time: `telegram_bot_token` in the `oan-campaigns-messaging` secret.)
2. **Register:** OAN Campaigns Settings -> Telegram Bot -> tick **Register Telegram Webhook** and save. A background job calls `setWebhook` with this site's URL (or Telegram Webhook URL, if set) and the generated Telegram Webhook Secret. The result is in Telegram Webhook Status. It runs again when you save the settings or change the bot token. Leave it unticked to register by hand:

   ```
   https://api.telegram.org/bot<TOKEN>/setWebhook?url=https://<host>/v1/telegram/webhook&secret_token=<SECRET>
   ```

   The token is the whole BotFather value, colon included, right after `bot`.

3. **Bot link.** OAN Campaigns Settings, Bot Link: `https://t.me/<bot_username>`.
4. Check: `https://api.telegram.org/bot<TOKEN>/getWebhookInfo` shows no `last_error_message`. Send `/start` to the bot and expect a reply.

## Notes

- A bot has one webhook. `setWebhook` replaces any existing one, so run `getWebhookInfo` first.
- Linking a farmer also needs the Beneficiary API URL and the Keycloak service account in OAN Campaigns Settings.
- Never commit or paste the token.
