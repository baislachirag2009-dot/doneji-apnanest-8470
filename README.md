# ApnaNest

GharConnect (ApnaNest) is a private family app: a welcome and login page, members create or join a family with a code, then share events on the calendar, memories, a shopping list, home tasks, birthday reminders, family games with scores, their own reminders and notifications, premium memberships with a history, monthly gift codes managed privately by the verified app owner and redeemed once per account, and per-member Hindi or English language and privacy settings.

Built by its owner on [DoneJi](https://doneji.app). The owner read the code and passed the X-ray: explained it, found the lines that matter, and changed it by hand before it could ship.

## Run it locally

1. pip install -r requirements.txt
2. python app.py: it creates the tables and the sample rows on the first run.
3. Sign up first through "I run this as the app owner": that account runs the app.

## Deployment

- **App**: Vercel, auto-deploys on every push to `main`
- **Database**: Supabase; the schema lives in `supabase/migrations/` and applies automatically on push
