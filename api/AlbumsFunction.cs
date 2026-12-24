using System.Net;
using System.Text.Json;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;
using Microsoft.Data.SqlClient;
using Microsoft.Extensions.Logging;

namespace Entckidu.Api;

/// <summary>
/// GET /api/albums – every album in the Azure SQL table dbo.Albums, sorted by artist and album.
/// Answers 200 with [{ id, artist, album, artists, sortNames }]
/// (artist = the text on the cover), 503 when the database can't be reached
/// (asleep and waking, or paused for the month); the page then shows its saved copy.
/// The connection string comes from the app setting SQL_CONNECTION_STRING (never from a file in git).
/// </summary>
public sealed class AlbumsFunction(ILogger<AlbumsFunction> log)
{
    public sealed record AlbumRow(int Id, string Artist, string Album, List<string> Artists, List<string> SortNames);

    private static readonly JsonSerializerOptions Json = new(JsonSerializerDefaults.Web);

    // Keep the list in memory for 10 minutes: fewer database wake-ups, fewer free vCore seconds used.
    private static List<AlbumRow>? cached;
    private static DateTime cachedAt;
    private static readonly TimeSpan CacheFor = TimeSpan.FromMinutes(10);

    [Function("albums")]
    public async Task<HttpResponseData> Run(
        [HttpTrigger(AuthorizationLevel.Anonymous, "get", Route = "albums")] HttpRequestData req,
        CancellationToken ct)
    {
        var connectionString = Environment.GetEnvironmentVariable("SQL_CONNECTION_STRING");
        if (string.IsNullOrWhiteSpace(connectionString))
        {
            log.LogError("SQL_CONNECTION_STRING is not set");
            return await Answer(req, HttpStatusCode.ServiceUnavailable, new { error = "database not configured" }, 0);
        }

        try
        {
            var albums = cached;
            if (albums is null || DateTime.UtcNow - cachedAt > CacheFor)
            {
                albums = await ReadAlbums(connectionString, ct);
                cached = albums;
                cachedAt = DateTime.UtcNow;
            }
            return await Answer(req, HttpStatusCode.OK, albums, 600);
        }
        catch (SqlException e)
        {
            // 40613 = database not available right now (waking up, or paused until next month)
            log.LogWarning(e, "Database not reachable (SQL error {Number})", e.Number);
            return await Answer(req, HttpStatusCode.ServiceUnavailable, new { error = "database asleep, try again later" }, 0);
        }
    }

    private static async Task<List<AlbumRow>> ReadAlbums(string connectionString, CancellationToken ct)
    {
        // A sleeping serverless database can refuse the first tries while it wakes: retry a few times.
        var builder = new SqlConnectionStringBuilder(connectionString) { ConnectRetryCount = 3, ConnectRetryInterval = 10, ConnectTimeout = 60 };

        await using var conn = new SqlConnection(builder.ConnectionString);
        await conn.OpenAsync(ct);
        // One row per album and artist. LEFT JOIN keeps an album that has no artist links yet.
        const string sql = """
            SELECT al.Id, al.Artist, al.Album, ar.Name, ISNULL(ar.SortName, ar.Name)
            FROM dbo.Albums al
            LEFT JOIN dbo.AlbumArtists aa ON aa.AlbumId = al.Id
            LEFT JOIN dbo.Artists ar ON ar.Id = aa.ArtistId
            ORDER BY al.Artist, al.Album, al.Id, aa.Position;
            """;
        await using var cmd = new SqlCommand(sql, conn);
        await using var reader = await cmd.ExecuteReaderAsync(ct);

        var list = new List<AlbumRow>();
        while (await reader.ReadAsync(ct))
        {
            var id = reader.GetInt32(0);
            if (list.Count == 0 || list[^1].Id != id)
                list.Add(new AlbumRow(id, reader.GetString(1), reader.GetString(2), [], []));
            if (!reader.IsDBNull(3))
            {
                list[^1].Artists.Add(reader.GetString(3));
                list[^1].SortNames.Add(reader.GetString(4));
            }
        }
        return list;
    }

    private static async Task<HttpResponseData> Answer(HttpRequestData req, HttpStatusCode status, object body, int cacheSeconds)
    {
        var res = req.CreateResponse(status);
        res.Headers.Add("Content-Type", "application/json; charset=utf-8");
        res.Headers.Add("Cache-Control", cacheSeconds > 0 ? $"public, max-age={cacheSeconds}" : "no-store");
        await res.WriteStringAsync(JsonSerializer.Serialize(body, Json));
        return res;
    }
}
