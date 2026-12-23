-- 005: lets the snapshot Function App read dbo.Albums with its managed identity (no password).
-- Run once, in the Azure portal: database entckiduSqlDb -> Query editor, signed in as the Entra admin.
-- The user name must be EXACTLY the name of the Function App (its identity has the same name).
-- Safe to run twice. SELECT on this one table is all the job needs.

IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'entckidu-snapshot')
    CREATE USER [entckidu-snapshot] FROM EXTERNAL PROVIDER;

GRANT SELECT ON OBJECT::dbo.Albums TO [entckidu-snapshot];

-- Check: should show the user (type E = external) with a SELECT permission on Albums.
SELECT p.name, p.type_desc, pr.permission_name, pr.state_desc, OBJECT_NAME(pr.major_id) AS on_object
FROM sys.database_principals p
LEFT JOIN sys.database_permissions pr ON pr.grantee_principal_id = p.principal_id
WHERE p.name = N'entckidu-snapshot';

/* Only if CREATE USER ... FROM EXTERNAL PROVIDER fails because the server cannot look the identity up in Entra:
   create the user from the identity's Application (client) ID instead. You find that ID in the Azure portal under
   Microsoft Entra ID -> Enterprise applications -> (filter: Managed Identities) -> the Function App -> Application ID.
   Paste it below, run these lines instead of the CREATE USER above, then run the GRANT again.

   DECLARE @appId UNIQUEIDENTIFIER = '00000000-0000-0000-0000-000000000000';
   DECLARE @sid VARCHAR(64) = CONVERT(VARCHAR(64), CONVERT(VARBINARY(16), @appId), 1);
   EXEC('CREATE USER [entckidu-snapshot] WITH SID = ' + @sid + ', TYPE = E;');
*/
