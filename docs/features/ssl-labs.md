# SSL Labs

CaddyBuddy integrates with the Qualys SSL Labs API for public HTTPS endpoints.

## Configure registration

Open **Settings → SSL Labs**, enter the email address used for SSL Labs API requests, and select **Register with SSL Labs**. CaddyBuddy stores the address and displays a masked version after saving.

Leaving the email empty disables SSL Labs integration.

## Run assessments

The SSL Labs page lists the domains of all sites served over HTTPS, including disabled sites. Search by site or domain, select a rating, or use the **All**, **Issues**, and **Not scanned** quick filters. **Clear** resets the filters. For each domain you can:

- start a fresh assessment;
- inspect the latest grade and endpoint details;
- open the full report on SSL Labs;
- enable or disable a weekly or monthly schedule for each domain.

Only concrete public hostnames are accepted. Local names, private addresses, URLs, and malformed hostnames are rejected.

## Rank history

Assessment grades are sampled for the dashboard history. Set retention under **Settings → SSL Labs**. Slider steps are 7, 14, 30, 90 and 180 days, 1 year, then **Unlimited** at the right end. Unlimited is the factory default and disables pruning; older samples remain until you choose a finite window.

## External-service considerations

SSL Labs assessments are performed by an external service and can take several minutes. The target must be publicly reachable on HTTPS, and API availability or rate limits can delay results.
