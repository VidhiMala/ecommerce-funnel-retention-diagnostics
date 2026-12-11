// TEST DOUBLE ONLY (tests/test_run_checks_script.py): answers powerbi/tools/run_checks.ps1's queries from a JSON
// file of canned responses named by the MOCK_ADOMD environment variable. No Analysis Services engine is involved.
// Each entry: {"match": regex, "columns": [...], "types": ["s"|"l"|"d"|"b"], "rows": [[...]]} or
// {"match": regex, "error": "message"} to make the query fail the way the real engine does.
using System; using System.Data; using System.IO; using System.Text.Json; using System.Text.RegularExpressions;
namespace Microsoft.AnalysisServices.AdomdClient {
  public class AdomdConnection {
    public AdomdConnection(string cs) { }
    public void Open() { } public void Close() { } public void ChangeDatabase(string db) { }
    public DataSet GetSchemaDataSet(string name, object r) { var ds = new DataSet(); var t = ds.Tables.Add(); t.Columns.Add("CATALOG_NAME"); t.Rows.Add("mockdb"); return ds; }
    public AdomdCommand CreateCommand() => new AdomdCommand();
  }
  public class AdomdCommand { public string CommandText { get; set; } public int CommandTimeout { get; set; } }
  public class AdomdErrorResponseException : Exception { public AdomdErrorResponseException(string m) : base(m) { } }
  public class AdomdDataAdapter {
    readonly AdomdCommand c; public AdomdDataAdapter(AdomdCommand c) { this.c = c; }
    public int Fill(DataTable dt) {
      var doc = JsonDocument.Parse(File.ReadAllText(Environment.GetEnvironmentVariable("MOCK_ADOMD")));
      foreach (var e in doc.RootElement.EnumerateArray()) {
        if (!Regex.IsMatch(c.CommandText, e.GetProperty("match").GetString(), RegexOptions.Singleline)) continue;
        if (e.TryGetProperty("error", out var err)) throw new AdomdErrorResponseException(err.GetString());
        var cols = e.GetProperty("columns"); var types = e.GetProperty("types");
        for (int i = 0; i < cols.GetArrayLength(); i++) dt.Columns.Add(cols[i].GetString(), types[i].GetString() switch { "d" => typeof(double), "l" => typeof(long), "b" => typeof(bool), _ => typeof(string) });
        foreach (var r in e.GetProperty("rows").EnumerateArray()) {
          var vals = new object[r.GetArrayLength()];
          for (int i = 0; i < vals.Length; i++) { var v = r[i]; vals[i] = v.ValueKind switch { JsonValueKind.Null => DBNull.Value, JsonValueKind.Number => (types[i].GetString() == "l" ? (object)v.GetInt64() : v.GetDouble()), JsonValueKind.True => true, JsonValueKind.False => false, _ => v.GetString() }; }
          dt.Rows.Add(vals);
        }
        return dt.Rows.Count;
      }
      throw new AdomdErrorResponseException("MOCK: no canned response for query: " + c.CommandText);
    }
  }
}
