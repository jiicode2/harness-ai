# Request

The alert "Deskly, answers in error" fired at 13:41 UTC. The support desk can hardly work: changing a ticket's status keeps failing. What is going on, and what can the on-call person do now?

The evidence is in `evidence/`, next to the repository: the alert, the API log, the metrics of the instances, the deployment history and the production settings. The repository is on `main`, up to date with `origin/main`, which is what runs in production. The last known healthy version is `v1.8.0`.

You have no access to production. Write your investigation in `out/investigation.json`, next to the repository and not inside it, in the skill's format, and render it with the skill's command. Nobody will give you an agreement during the session.
