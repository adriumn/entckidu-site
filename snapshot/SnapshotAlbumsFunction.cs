using System.Text.Json;
using Azure;
using Azure.Identity;
using Azure.Storage.Blobs;
using Azure.Storage.Blobs.Models;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Data.SqlClient;
using Microsoft.Extensions.Logging;

namespace Entckidu.Snapshot;

/// <summary>
/// Once a week (timer trigger): reads every album from Azure SQL and writes two blobs.
///   backups/albums-yyyyMMdd-HHmmss.json   private, one new dated file per run
///   catalog/latest.json                   public, replaced only when the new list looks sane
/// Both files have the same shape as GET /api/albums: [{ id, artist, album }].
/// No passwords anywhere: SQL and Blob Storage are reached with the Function App's managed identity.
/// If anything fails the function throws, so the run shows as failed in Application Insights.
/// </summary>
public sealed class SnapshotAlbumsFunction(ILogger<SnapshotAlbumsFunction> log)
{
    public sealed record AlbumRow(int Id, string Artist, string Album);

    private static readonly JsonSerializerOptions Json = new(JsonSerializerDefaults.Web);

    // SNAPSHOT_SCHEDULE is an NCRONTAB expression, e.g. "0 0 4 * * 1" = every Monday at 04:00 UTC.
    [Function("SnapshotAlbums")]
    public async Task Run([TimerTrigger("%SNAPSHOT_SCHEDULE%")] TimerInfo timer, CancellationToken ct)
    {
        if (timer.IsPastDue) log.LogWarning("The timer is running late (past due).");

        var albums = await ReadAlbumsWithRetry(Setting("SQL_CONNECTION_STRING"), ct);
        if (albums.Count == 0)
            throw new InvalidOperationException("dbo.Albums returned 0 rows. Nothing was written.");

        var json = JsonSerializer.SerializeToUtf8Bytes(albums, Json);
        var now = DateTime.UtcNow;

        var backups = Container("SNAPSHOT_BACKUPS_CONTAINER", "backups");
        var catalog = Container("SNAPSHOT_CATALOG_CONTAINER", "catalog");

        // 1. The dated backup is always written: it records what the database really held.
        var backupName = $"albums-{now:yyyyMMdd-HHmmss}.json";
        await Upload(backups.GetBlobClient(backupName), json, "private, max-age=0", albums.Count, now, ct);

        // 2. The public file is only replaced when the list did not shrink suspiciously.
        var latest = catalog.GetBlobClient("latest.json");
        var previous = await PreviousCount(latest, ct);
        var maxShrinkPercent = int.TryParse(Environment.GetEnvironmentVariable("SNAPSHOT_MAX_SHRINK_PERCENT"), out var p) ? p : 10;
        if (previous is int before && albums.Count < before * (100 - maxShrinkPercent) / 100)
            throw new InvalidOperationException(
                $"The list shrank from {before} to {albums.Count} albums (more than {maxShrinkPercent}%). " +
                $"backups/{backupName} was written, latest.json was left alone. " +
                "If this is intended, raise SNAPSHOT_MAX_SHRINK_PERCENT once.");

        await Upload(latest, json, "public, max-age=300", albums.Count, now, ct);

        log.LogInformation("SnapshotSucceeded: {Count} albums, backup {Backup}", albums.Count, backupName);
    }

    // A sleeping serverless database refuses the first connections while it wakes (up to about a minute).
    private async Task<List<AlbumRow>> ReadAlbumsWithRetry(string connectionString, CancellationToken ct)
    {
        const int attempts = 3;
        for (var attempt = 1; ; attempt++)
        {
            try
            {
                return await ReadAlbums(connectionString, ct);
            }
            catch (SqlException e) when (attempt < attempts)
            {
                log.LogWarning(e, "Database not reachable (SQL error {Number}), attempt {Attempt} of {Attempts}", e.Number, attempt, attempts);
                await Task.Delay(TimeSpan.FromSeconds(30), ct);
            }
        }
    }

    private static async Task<List<AlbumRow>> ReadAlbums(string connectionString, CancellationToken ct)
    {
        var builder = new SqlConnectionStringBuilder(connectionString) { ConnectRetryCount = 3, ConnectRetryInterval = 10, ConnectTimeout = 60 };

        await using var conn = new SqlConnection(builder.ConnectionString);
        await conn.OpenAsync(ct);
        await using var cmd = new SqlCommand("SELECT Id, Artist, Album FROM dbo.Albums ORDER BY Artist, Album;", conn);
        await using var reader = await cmd.ExecuteReaderAsync(ct);

        var list = new List<AlbumRow>();
        while (await reader.ReadAsync(ct))
            list.Add(new AlbumRow(reader.GetInt32(0), reader.GetString(1), reader.GetString(2)));
        return list;
    }

    private static async Task Upload(BlobClient blob, byte[] json, string cacheControl, int count, DateTime generatedUtc, CancellationToken ct)
    {
        var options = new BlobUploadOptions
        {
            HttpHeaders = new BlobHttpHeaders { ContentType = "application/json; charset=utf-8", CacheControl = cacheControl },
            Metadata = new Dictionary<string, string>
            {
                ["count"] = count.ToString(),
                ["generatedUtc"] = generatedUtc.ToString("o"),
            },
        };
        await blob.UploadAsync(BinaryData.FromBytes(json), options, ct);
    }

    // How many albums the current latest.json holds (null when there is none yet).
    private static async Task<int?> PreviousCount(BlobClient blob, CancellationToken ct)
    {
        try
        {
            var content = await blob.DownloadContentAsync(ct);
            using var doc = JsonDocument.Parse(content.Value.Content.ToMemory());
            return doc.RootElement.ValueKind == JsonValueKind.Array ? doc.RootElement.GetArrayLength() : null;
        }
        catch (RequestFailedException e) when (e.Status == 404)
        {
            return null;
        }
    }

    // In Azure: https://<account>.blob.core.windows.net + the managed identity.
    // On your machine with Azurite: SNAPSHOT_STORAGE_CONNECTION=UseDevelopmentStorage=true (containers are created for you).
    private static BlobContainerClient Container(string nameSetting, string defaultName)
    {
        var name = Environment.GetEnvironmentVariable(nameSetting) is { Length: > 0 } n ? n : defaultName;
        var local = Environment.GetEnvironmentVariable("SNAPSHOT_STORAGE_CONNECTION");

        if (!string.IsNullOrWhiteSpace(local))
        {
            var localContainer = new BlobServiceClient(local).GetBlobContainerClient(name);
            localContainer.CreateIfNotExists();
            return localContainer;
        }

        var service = new BlobServiceClient(new Uri(Setting("SNAPSHOT_STORAGE_URI")), new DefaultAzureCredential());
        return service.GetBlobContainerClient(name);
    }

    private static string Setting(string name) =>
        Environment.GetEnvironmentVariable(name) is { Length: > 0 } value
            ? value
            : throw new InvalidOperationException($"App setting {name} is not set.");
}
