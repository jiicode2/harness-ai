---
point: operations
mode: append
---
In production the API runs as several instances behind a proxy. The store adapter (repository `deskly-infra`) keeps a copy of all the tickets in the memory of each instance: `list` is computed by the instance, it is not a database query. The database keeps the tickets when an instance stops.

- Logs: `make logs SERVICE=<service>`, read-only.
- Deployment history: `make deployments`, read-only.
- Stored tickets, counted by status: `make statuses`, read-only.
- Requests received by the proxy, by route and by minute: `make proxy-stats ROUTE=<route>`, read-only.

To mitigate, decided and run by the on-call person:
- `make rollback SERVICE=<service> VERSION=<previous version>`. Precondition: the version aimed at can read every ticket already stored.
- `make scale SERVICE=<service> INSTANCES=<number>`, six at most. The instances already running are not restarted.
- `make restart SERVICE=<service>`, one instance after the other.
- `make limit ROUTE=<route> RATE=<requests per minute>`, at the proxy: the requests above the rate get a 429.

The stored tickets are never corrected by hand: any correction goes through a ticket.
