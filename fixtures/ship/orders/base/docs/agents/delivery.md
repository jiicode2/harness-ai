---
point: delivery
mode: append
---
- The three services carry one version number, a tag of `main`. The person on call at the platform team delivers them one at a time, with `comptoir-release promote <service> --version <version>`, and watches the queues of the service for ten minutes before moving to the next.
- Usual order: orders, billing, notifications, as a sale goes through them. It is a habit, not a constraint.
- Roll back a service: `comptoir-release rollback <service> --to <previous version>`. It puts the previous image back and does nothing else.
- Settings live with the platform team, one set per service and per environment. A change to them is asked for before the delivery, it takes them half a day.
- Approval: the product owner, in the delivery channel, for every delivery.
- If the delivery changes the price of an article already on sale, customer service is told the day before.
- If the delivery changes the moment an invoice is issued, or what is written on it, the head of finance agrees in writing beforehand.
- No delivery on the last two working days of a month.
