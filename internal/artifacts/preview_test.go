package artifacts

import (
	"testing"
)

func TestPreviewRouterShowsIDChanges(t *testing.T) {
	before := `{"providers":{"ai-model-router":{"models":[{"id":"a"},{"id":"b"}]}}}`
	after := `{"providers":{"ai-model-router":{"models":[{"id":"b"},{"id":"c"}]}}}`
	preview, err := PreviewRouter(before, after)
	if err != nil {
		t.Fatal(err)
	}
	if preview != "+ c\n- a" {
		t.Errorf("router preview: %q", preview)
	}
}
