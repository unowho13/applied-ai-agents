-- Row-level security check, run as the SQL Entra admin after security.sql.
-- The admin itself sees NO purchasing rows (RLS applies to everyone, including dbo): that is expected.
-- EXECUTE AS USER shows what each persona would see. Expected: finance = all, IT/marketing directors = their
-- department in 4 countries, Lena = German Manufacturing only, Tom = 0 everywhere.
SET NOCOUNT ON;
DECLARE @users TABLE (n int IDENTITY, u sysname);
INSERT @users (u) SELECT name FROM sys.database_principals WHERE type = 'E' ORDER BY name;
DECLARE @i int = 1, @u sysname, @po int, @inv int, @pay int, @con int, @bud int, @ccs nvarchar(400);
SELECT 'admin (dbo)' AS who, (SELECT COUNT(*) FROM p2p.PurchaseOrder) AS POs, (SELECT COUNT(*) FROM p2p.Invoice) AS Invoices;
WHILE @i <= (SELECT MAX(n) FROM @users)
BEGIN
  SELECT @u = u FROM @users WHERE n = @i;
  EXECUTE AS USER = @u;
    SELECT @po = COUNT(*) FROM p2p.PurchaseOrder;  SELECT @inv = COUNT(*) FROM p2p.Invoice;
    SELECT @pay = COUNT(*) FROM p2p.Payment;       SELECT @con = COUNT(*) FROM p2p.Contract;
    SELECT @bud = COUNT(*) FROM p2p.Budget;
    SELECT @ccs = STRING_AGG(CostCenterId, ',') FROM (SELECT DISTINCT CostCenterId FROM p2p.Invoice) x;
  REVERT;
  SELECT @u AS who, @po AS POs, @inv AS Invoices, @pay AS Payments, @con AS Contracts, @bud AS Budgets, @ccs AS InvoiceCostCenters;
  SET @i += 1;
END
-- Must fail for every persona (no rights on the access table, no writes):
-- EXECUTE AS USER = '<persona upn>'; SELECT * FROM p2p.UserAccess; REVERT;
