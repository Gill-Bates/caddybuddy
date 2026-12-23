# Dashboard

The dashboard provides a compact operational view of the connected Caddy installation.

## Runtime state

It reports:

- Caddy service status;
- detected Caddy version;
- service uptime, while Caddy is running;
- configured and enabled domain counts;
- valid and expired certificate counts.

A **Certificate warning** appears when certificates expire within 7 days.

The metrics refresh automatically without reloading the page.

Select the **Domains**, **Valid certificates**, or **Expired certificates** tile to open **Sites**. The certificate tiles open the site list; they do not apply a certificate-status filter.

## SSL Labs rank history

When SSL Labs is configured, the dashboard shows grade distribution and rank history for assessed domains. You can search for one domain and select a range of 30 days, 90 days (default), 180 days, or 1 year. Ranges longer than the retention window are not offered, except the default.

The retention setting is under **Settings → SSL Labs → SSL Labs History Retention**. Unlimited keeps all samples; finite windows prune older samples automatically.

## Certificate data

Certificate status is derived from Caddy's mounted certificate storage. If the storage path is unavailable, CaddyBuddy continues to manage sites but cannot provide complete certificate information.
