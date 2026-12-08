# Deploying OAN Campaigns

The app runs as its own Frappe site, the same way as the other OAN Frappe services: one image
with `oan_auth_service`, `oan_messaging_service` and `oan_campaigns`, the Helm chart
`helm/oan-campaigns-service` on the OAN `frappe-service` chart, PostgreSQL outside the chart, and
the API published through APISIX with the routes in `apisix/`.

| Piece                                         | Where                                                                                                 |
| --------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| Image build, chart packaging, deploy          | `Jenkinsfile`, `ci/package_chart.py`, `ci/deploy-helm.sh`, `ci/deploy-gateway.sh`                     |
| Site chart                                    | `helm/oan-campaigns-service` (release `campaigns`, namespace `campaigns`)                             |
| Settings written on every install and upgrade | `templates/site-settings.yaml` runs `oan_campaigns.site_settings.sync`                                |
| Gateway routes                                | `apisix/` (generated from the API spec by `openapi/generate_openapi_spec.py`; CI fails if they drift) |
| Values per environment                        | `helm/environments/<env>/oan-campaigns-service.yaml` and `oan-campaigns-gateway.yaml`                 |

## Before the first deploy

### 1. Fill in the environment values

Every value marked **Fill in** in `helm/environments/<env>/`. Until then they hold
`example.invalid` hosts, and the chart refuses to render without the domain, the image repository
and the site name.

| Value                                                                                                                    | What it is                                                                                                                      |
| ------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------- |
| `global.baseDomain`                                                                                                      | the environment's domain                                                                                                        |
| `frappe.image.repository`                                                                                                | the registry repository the Jenkinsfile pushes to (`ECR_REPO`)                                                                  |
| `frappe.dbHost`                                                                                                          | the shared PostgreSQL Service                                                                                                   |
| `frappe.persistence.worker.storageClass`                                                                                 | a ReadWriteMany class (the other OAN Frappe services use `nfs-csi`)                                                             |
| `frappe.jobs.createSite.siteName`, `frappe.nginx.environment.frappeSiteNameHeader`, `frappe.siteConfig.values.host_name` | the site's public host                                                                                                          |
| `campaignsSettings.*`                                                                                                    | beneficiary API, DA backend (DA Services prefix), Master Data, Bot Services, the service-account client id, the public bot link |
| `messagingSettings.base_url`                                                                                             | 8028 SMS gateway's HTTPS address (when `messagingSettings.enabled: 1`)                                                          |
| gateway `hosts`, `siteName`, `web.healthCheck.host`, `corsOriginRegexes`                                                 | the API's public host and the portal's origin                                                                                   |

### 2. Create the Secrets (once per environment, by hand, never in Git)

In namespace `campaigns`:

| Secret                    | Keys                                                                                   | Used for                                                                                                                      |
| ------------------------- | -------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `oan-campaigns-secrets`   | `keycloak_client_secret`, `master_data_token`, `event_token` (each optional)           | the service account that reads people and areas; the Master Data token when the Geo API is used; the registration event token |
| `oan-campaigns-messaging` | `client_secret`, `client_key`, `callback_secret`, `telegram_bot_token` (each optional) | 8028 SMS gateway credentials and Telegram bot token for `oan_messaging_service`                                               |
| `oan-campaigns-sentry`    | `dsn`                                                                                  | optional                                                                                                                      |

```bash
kubectl -n campaigns create secret generic oan-campaigns-secrets \
  --from-literal=keycloak_client_secret='<from Keycloak>' \
  --from-literal=event_token='<a long random value shared with the registries>'
kubectl -n campaigns create secret generic oan-campaigns-messaging \
  --from-literal=client_secret='<from 8028>' \
  --from-literal=callback_secret='<random shared secret>'
```

`ci/deploy-helm.sh` copies `oan-frappe-common-db` (the database root password) from the
`frappe-common` namespace. The chart itself creates `oan-campaigns-admin` and `oan-campaigns-jwt`
once and keeps them.

### 3. Register the app with the services it calls

- **8028 SMS gateway**: configure `messagingSettings.enabled: 1`, `messagingSettings.base_url`, and the 8028 credentials in `oan-campaigns-messaging` (`oan_messaging_service` sends directly to 8028).
- **Keycloak**: a confidential client with the client-credentials grant (the service account),
  allowed to read the Farmer and DA registry search, and Master Data.
- **Bot Services**: the app reads `GET /links/counts` for the linked counts.

### 4. Jenkins

A multibranch pipeline on this repository with the credentials the `Jenkinsfile` header lists. The
branch `develop` builds and deploys to dev and publishes the charts to `repository/develop/` of oan-helm.
`staging` rebuilds nothing: it promotes develop's chart and image for the same source tree to staging
(`ci/package_chart.py promote`) and publishes to `repository/staging/`. Bring develop into `staging`
with a pull request.

## Known limits of this release

- **Gateway failure details** read `oan_failure_code` and `oan_provider_status` from
  `oan_messaging_service`'s outbox (`OAN Message`).
- **Portal sign-in through the registry IAM is not configured by this chart.** The portal
  (`oan_campaigns_ui`) forwards the user's IAM token; the backend accepts it only after
  `oan_auth_service` is told how to map that IAM application's roles to Campaign Manager,
  Campaign Approver and Campaign Viewer (its "OAN IAM Service" records, as other OAN services
  configure them). Set that up with the platform team before the portal is used.
- **Rate limits count per gateway node** (`policy: local` in `openapi/generate_openapi_spec.py`).
  To count across nodes, switch the tiers to `redis` and set `APISIX_REDIS_HOST` and
  `APISIX_REDIS_PORT` when generating.
- Frappe's own set-up logs record the site-creation password inside the site volume. That is the
  framework's behaviour; the passwords come from Secrets and are not in Git.

## Checks

- `helm lint` and `helm template` of both charts with each environment's values
  (the helm-lint workflow runs the lint).
- After a deploy: the site-settings Job completed; `GET https://<api host>/v1/campaigns/health`
  through the gateway answers 200; in the desk, OAN Campaigns Settings shows the hosts and the
  secrets as set.
