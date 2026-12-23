# snapshot: the weekly albums snapshot

A timer-triggered Azure Function (.NET 10 isolated) in its own Function App on the **Flex Consumption** plan.
It is **not** part of the Static Web Apps deploy: it lives outside `api/`, which is the only folder that deploy builds.

Every Monday at 04:00 UTC it:

1. reads `dbo.Albums` from Azure SQL with its **managed identity** (no password anywhere);
2. writes `backups/albums-yyyyMMdd-HHmmss.json` (private, one new dated file per run);
3. replaces `catalog/latest.json` (public), same shape as `/api/albums`: `[{ id, artist, album }]`.

Safety rules: 0 rows = nothing written and the run fails. If the list shrank by more than 10% the dated backup is still
written but `latest.json` is left alone and the run fails (set `SNAPSHOT_MAX_SHRINK_PERCENT` once if the drop is intended).
A failed run shows up as a failed request in Application Insights, which is what the alerts watch.

Files: `SnapshotAlbumsFunction.cs` (the job), `Program.cs`, `Snapshot.csproj`, `host.json`,
`local.settings.sample.json`, `deploy-snapshot.yml.example` (draft deploy workflow), `../sql/005-grant-snapshot-function.sql`,
`../tools/check-snapshot.py`.

## Setup order (Azure portal)

Do this after the Pay-As-You-Go upgrade: new resources made on the trial are disabled with it on 22 Dec if you forget.
Names below are suggestions. Storage account names must be globally unique (3-24 lowercase letters and digits);
the Function App name too, and the SQL user in `005` must match the Function App name.

1. **Storage account** `stentckidudata`: Standard, **LRS**, Hot, same region as the SQL server.
   Advanced: leave "Allow enabling anonymous access on individual containers" on (needed for `catalog`).
   Data protection: soft delete for blobs, 7 days.
   - Containers: `catalog` with anonymous access level **Blob**; `backups` **Private**.
   - Resource sharing (CORS) on the Blob service: allowed origin `https://entckidu.net`, methods `GET, HEAD`,
     allowed and exposed headers `*`, max age `3600`.
   - Lifecycle management, "Code view", replace with:
     ```json
     {"rules":[{"enabled":true,"name":"age-out-backups","type":"Lifecycle","definition":{
       "actions":{"baseBlob":{"tierToCool":{"daysAfterModificationGreaterThan":30},"delete":{"daysAfterModificationGreaterThan":90}}},
       "filters":{"blobTypes":["blockBlob"],"prefixMatch":["backups/"]}}}]}
     ```
2. **Function App** `entckidu-snapshot`: Flex Consumption, runtime .NET (isolated) 10 LTS, same region, 2048 MB instances,
   system-assigned managed identity for its own storage, Application Insights = the existing `entckidu-insights`.
   If the wizard offers a choice, use identity-based (not key-based) access to the host storage.
3. **Roles**: the identity needs "Storage Blob Data Contributor" on `catalog` and `backups`
   (storage account -> container -> Access control (IAM) -> Add role assignment -> Managed identity -> the Function App).
   If the wizard already gave it a broader role on the whole account, that works for now; narrowing it is a good exercise.
4. **SQL**: run `sql/005-grant-snapshot-function.sql` in the Query editor as the Entra admin.
   The server firewall already has "Allow Azure services".
5. **App settings** (Function App -> Environment variables):

   | Name | Value |
   |---|---|
   | `SQL_CONNECTION_STRING` | `Server=tcp:entckidu-sql.database.windows.net,1433;Database=entckiduSqlDb;Authentication=Active Directory Default;Encrypt=True;` |
   | `SNAPSHOT_STORAGE_URI` | `https://stentckidudata.blob.core.windows.net` |
   | `SNAPSHOT_SCHEDULE` | `0 0 4 * * 1` |

   Neither value contains a secret. Optional: `SNAPSHOT_MAX_SHRINK_PERCENT` (default 10).
6. **Deploy** (you commit and push as usual):
   - Visual Studio: right-click the `Snapshot` project -> Publish -> Azure -> Azure Function App (Linux) -> pick the app.
     Check that your Visual Studio version lists Flex Consumption apps; if not, use the workflow.
   - or GitHub Actions: follow the notes in `deploy-snapshot.yml.example`.
7. **Test**: Function App -> Functions -> `SnapshotAlbums` -> Test/Run -> Run. Expect two new blobs.
   **Run it twice**: the second run must overwrite `latest.json` without errors. Then compare with the saved copy:
   `python3 tools/check-snapshot.py https://stentckidudata.blob.core.windows.net/catalog/latest.json`.
   If Test/Run is not offered for a Flex app, set `SNAPSHOT_SCHEDULE` to `0 */5 * * * *` for one test, wait for the next tick, then set it back.
   Look at SQL database -> Overview -> "Free amount remaining" before and after to see what a wake costs.
8. **Alerts** (Application Insights `entckidu-insights` -> Alerts -> Create; the screen shows the estimated monthly price, check it):
   - Failure: `requests | where cloud_RoleName =~ "entckidu-snapshot" and name == "SnapshotAlbums" and success == false`,
     fires when the count is greater than 0. An action group sends the email.
   - Silence (the timer never fired): `requests | where cloud_RoleName =~ "entckidu-snapshot" and name == "SnapshotAlbums" and success == true | where timestamp > ago(8d)`,
     fires when the count is 0, evaluated once a day.
   Log-search alert rules have a small monthly fee, a metric alert is cheaper if one fits.
9. **Restore drill**: download the newest `backups/` file in the portal, run `tools/check-snapshot.py` on it,
   then load it into a scratch table (`OPENJSON`) and compare row counts. A backup you never restored is only a hope.

## Run it on your machine

Copy `local.settings.sample.json` to `local.settings.json` (git ignores it), start Azurite, open the repo folder in Visual
Studio and press F5. With `SNAPSHOT_STORAGE_CONNECTION=UseDevelopmentStorage=true` the blobs go to Azurite (the containers
are created for you); SQL is the real database, reached with the account you are signed in with in Visual Studio
(your IP is already allowed). This wakes the free database and uses a few hundred vCore-seconds.
To run once now instead of waiting for Monday, temporarily set `SNAPSHOT_SCHEDULE` to `*/30 * * * * *`.

## Later: use latest.json as the page's fallback

When `catalog/latest.json` exists, `site/albums.html` can try it before the repo copy. In the `.catch` of
`getJson("api/albums", 25000)` replace the `getJson("data/albums.json", 10000)` call with a chain like:

```js
getJson("https://stentckidudata.blob.core.windows.net/catalog/latest.json", 8000)
  .then(function (d) { load(d, "weekly snapshot"); })
  .catch(function () {
    return getJson("data/albums.json", 10000).then(function (d) { load(d, "saved copy"); });
  })
  .catch(function () { count.textContent = "the shelf could not be loaded"; });
```

Keep `data/albums.json`: it is the last resort and needs no CORS rule or second origin.
