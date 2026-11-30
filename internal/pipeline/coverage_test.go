package pipeline

import (
	"context"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/luiul/orchard/internal/model"
	"github.com/luiul/orchard/internal/paths"
	"github.com/luiul/orchard/internal/probe"
	"github.com/luiul/orchard/internal/router"
)

func TestRouterProbeRejectsDifferentDiscoveryEndpoint(t *testing.T) {
	swapSeams(t)
	cfg := testConfig()
	cfg.RouterBaseURL = "https://different.invalid/v1"
	if _, err := Run(context.Background(), cfg, true, false); err == nil {
		t.Fatal("accepted a different probe endpoint")
	}
}

func TestRouterProbeRejectsMissingDefinition(t *testing.T) {
	swapSeams(t)
	fetchRouter = func(context.Context, paths.Config) (router.Deployment, error) {
		return router.Deployment{Reachable: true, Deployed: []string{"missing"}}, nil
	}
	if _, err := Run(context.Background(), testConfig(), true, false); err == nil {
		t.Fatal("accepted missing definition")
	}
}

func TestNewRouterModelUsesIsolatedPiConfigAndCleansUp(t *testing.T) {
	swapSeams(t)
	var staged string
	probeAll = func(_ context.Context, targets []probe.Target, _ paths.Config) probe.Batch {
		results := make([]probe.Outcome, 0, len(targets))
		for _, target := range targets {
			staged = target.AgentDir
			data, err := os.ReadFile(filepath.Join(staged, "models.json"))
			if err != nil {
				t.Fatal(err)
			}
			if !strings.Contains(string(data), `"id": "r3-unknown"`) || !strings.Contains(string(data), `"id": "r1"`) {
				t.Fatal("missing staged router model")
			}
			if target.Provider != model.Router || strings.Contains(string(data), "google-vertex") {
				t.Fatal("unrelated provider in probe")
			}
			results = append(results, probe.Outcome{ID: target.ID, Provider: target.Provider, Status: probe.OK})
		}
		return probe.Batch{Outcomes: results}
	}
	p, err := Run(context.Background(), testConfig(), true, false)
	if err != nil {
		t.Fatal(err)
	}
	if !slices.Contains(p.InvocableRouter(), "r3-unknown") {
		t.Fatal("new router ID not probed")
	}
	if _, err := os.Stat(staged); !os.IsNotExist(err) {
		t.Fatal("staged config not removed")
	}
}

func TestSyncReadyRequiresCompleteRouterEvidence(t *testing.T) {
	for _, scenario := range []string{"complete", "unreachable", "missing", "failed", "systemic", "skipped", "tripped", "no probes", "empty"} {
		t.Run(scenario, func(t *testing.T) {
			p := &Pipeline{Router: router.Deployment{Reachable: true, Deployed: []string{"r1"}}, RouterCandidates: []string{"r1"}, Probes: &probe.Batch{Outcomes: []probe.Outcome{{Provider: model.Router, ID: "r1", Status: probe.OK}}}}
			switch scenario {
			case "unreachable":
				p.Router.Reachable = false
			case "missing":
				p.RouterCandidates = nil
			case "failed":
				p.Probes.Outcomes[0].Status = probe.FAIL
			case "systemic":
				p.Probes.Outcomes[0].Systemic = true
			case "skipped":
				p.Probes.Outcomes[0].Status = probe.SKIP
			case "tripped":
				p.Probes.Tripped = true
			case "no probes":
				p.Probes = nil
			case "empty":
				p.Router.Deployed = nil
				p.RouterCandidates = nil
				p.Probes.Outcomes = nil
			}
			if err := p.SyncReady(); (err == nil) != (scenario == "complete") {
				t.Fatalf("unexpected readiness: %v", err)
			}
		})
	}
}

func TestStageRouterConfigRequiresValidModelsFile(t *testing.T) {
	if _, err := stageRouterConfig(filepath.Join(t.TempDir(), "missing"), nil); err == nil {
		t.Fatal("accepted missing config")
	}
}

func TestStageRouterConfigRejectsInvalidTokenLimits(t *testing.T) {
	swapSeams(t)
	for _, entry := range []router.Entry{{ID: "r1", MaxTokens: 100}, {ID: "r1", ContextWindow: 100}} {
		if _, err := stageRouterConfig("fixture", map[string]router.ModelEntry{"r1": {Entry: entry}}); err == nil {
			t.Fatal("accepted invalid token limits")
		}
	}
}
