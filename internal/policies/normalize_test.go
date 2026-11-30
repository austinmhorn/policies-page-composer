package policies

import "testing"

func TestNormalizeRetainsComplexNumbersAndKeywords(t *testing.T){
 pages:=[]map[string]any{{"id":"page-1","created_time":"2024-06-05T12:00:00Z","last_edited_time":"2026-11-19T21:30:00Z","properties":map[string]any{
  "Status":map[string]any{"type":"status","status":map[string]any{"name":"Active"}},
  "Name":map[string]any{"type":"title","title":[]any{map[string]any{"plain_text":"Entrata – "},map[string]any{"plain_text":"How To"}}},
  "Number":map[string]any{"type":"rich_text","rich_text":[]any{map[string]any{"plain_text":"1.10 Entrata"}}},
  "Manual":map[string]any{"type":"select","select":map[string]any{"name":"Resource and Forms Library"}},
  "Deep Link":map[string]any{"type":"url","url":"https://example.test/path"},
  "Keywords":map[string]any{"type":"multi_select","multi_select":[]any{map[string]any{"name":"Leasing"},map[string]any{"name":"How To"}}},
 }}}
 got:=Normalize(pages)
 if len(got)!=1 {t.Fatalf("length %d",len(got))}
 if got[0].Title!="Entrata – How To" || got[0].Number!="1.10 Entrata" || len(got[0].Keywords)!=2 || got[0].NotionPageID!="page-1" || got[0].Status!="Active" || got[0].CreatedTime!="2024-06-05T12:00:00Z" || got[0].LastEditedTime!="2026-11-19T21:30:00Z" {t.Fatalf("unexpected policy: %+v",got[0])}
}

func TestArchivedPagesOmitted(t *testing.T){
 got:=Normalize([]map[string]any{{"archived":true},{"in_trash":true}})
 if len(got)!=0 {t.Fatal(got)}
}
