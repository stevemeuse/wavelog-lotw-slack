# wavelog-lotw-slack

Posts new [Wavelog](https://github.com/wavelog/wavelog) LoTW confirmations to Slack.

These are starred and listed first, judged on LoTW confirmations only:

- a new country on a band
- a new 4-character grid on a band, from 6m up
- a new FFMA grid on 6m, with your running total out of 488

```
*2 new LoTW confirmations*
• *K5ABC* 6m FT8, 2026-06-14 01:12 UTC, USA :star: *new FFMA grid: EM12 (2 of 488)*
• *W1AW* 20m CW, 2026-12-20 18:30 UTC, USA
```

## Requirements

- Python 3 (standard library only)
- Wavelog with its MariaDB or MySQL database in a Docker container
- A user that can run `docker exec` on that host
- A Slack [incoming webhook](https://api.slack.com/messaging/webhooks)

## Setup

On the Docker host:

```sh
git clone https://github.com/stevemeuse/wavelog-lotw-slack.git
cd wavelog-lotw-slack
cp config.example config
chmod 600 config
```

Put your webhook URL in `config`, and change `DB_CONTAINER` if your database
container has another name. Keep `config` private: anyone with the webhook URL
can post to your channel.

Check that it can read the database, without posting or saving anything:

```sh
./lotw_slack.py --dry-run
```

Then run it from cron, for example every 15 minutes:

```
*/15 * * * * $HOME/wavelog-lotw-slack/lotw_slack.py
```

The first real run records your existing confirmations in `seen.json` without
posting them. Later runs post only new ones. The script only reads the Wavelog
database.
