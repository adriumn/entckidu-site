-- 009: rename the artist "Infel" to "Infel Gamothrate".
-- Run BEFORE 002, otherwise 002 adds the album a second time. Safe to run again.

UPDATE dbo.Albums SET Artist = N'Infel Gamothrate'
WHERE Artist = N'Infel' AND Album = N'Music for the Best Men'
  AND NOT EXISTS (SELECT 1 FROM dbo.Albums x WHERE x.Artist = N'Infel Gamothrate' AND x.Album = N'Music for the Best Men');

SELECT Id, Artist, Album FROM dbo.Albums WHERE Artist LIKE N'Infel%';
