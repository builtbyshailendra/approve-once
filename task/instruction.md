The approvals service in `/app` lets the on-call lead approve an action that an AI agent proposed, such as rolling back a deployment. Last week one approval rolled production back twice. Fix the service so that all of this always holds:

1. An approved action runs exactly once, however many people approve it at the same moment.
2. Every approval gets one decision. When an approve, a reject, an edit, an expiry or a change freeze arrive together, one of them wins, the callers who lost get a 409, and the stored record matches what really happened.
3. The action that runs is exactly the one the approver saw.
4. If a server is killed partway through an approval, `python -m approvals recover` finishes that approval, and the action still runs only once.
5. One slow action doesn't hold up other approvals.

In production, several copies of the server run on different machines and share nothing but the PostgreSQL database. For a change freeze, ops runs `ops/freeze.sql` straight against that database. You can't change that file or how it's run.

Keep the HTTP API and the commands as `README.md` describes them, and keep the existing table and column names (you can add to them). Use only the Python packages that are already installed.

Your work is graded on the `/app/approvals` folder. The grader starts from an empty database, runs `python -m approvals migrate`, starts several copies of the server and sends them conflicting requests.
