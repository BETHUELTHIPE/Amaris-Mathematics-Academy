# Amaris staging power-control acceptance

Requested policy (Africa/Johannesburg): offline from 21:00 daily, begin preparation in time for healthy service by 10:00; between 10:00 and 21:00 consider a pause after 30 continuous minutes of verified inactivity.

No infrastructure changes are made by the accompanying preflight. Before enabling either schedule:

* Capture exact task revisions and immutable image digests, boot capacity, worker/scheduler counts, autoscaling settings, and a known-good restart path that does not depend on staging being reachable. Confirm new jobs and logins can be blocked during draining.
* Protect the network gateway and NAT and any shared dependencies. Do not scale an EC2 Auto Scaling group down as a substitute for stopping existing servers; it may terminate hosts. Restore reliable HTTPS on the approved endpoint, then verify morning startup and both replicas with synthetic login.
* Default daytime wake to a restricted control outside the site. It must be idempotent and refuse activation during the overnight window unless an explicit maintenance override is recorded. Do not expose a public endpoint that lets anonymous requests start billable compute.
* A zero request graph is not enough. Present consecutive request/session signals (exclude health checks, not real requests), an empty and healthy queue without unacknowledged or scheduled work, no running or imminent DAGs, no payment/webhook processing, and no deployment. Missing data blocks sleep.
* Nightly pause and daytime auto-pause are distinct release gates. Test overnight lifecycle first, independent morning wake/failure alert, then daytime idle and wake. Protect production and data services. Never enable an irreversible termination path.

Scheduled time may begin ahead of 10:00 to meet the 10:00 availability deadline. No timing or savings are confirmed until rehearsal. Cost estimates must exclude always-on storage, ALB, gateways and database charges.
