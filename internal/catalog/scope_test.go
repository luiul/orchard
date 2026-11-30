package catalog

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/luiul/orchard/internal/model"
)

func TestResolveScopePreservesPiProviderQualifiedMatches(t *testing.T) {
	old := runScope
	t.Cleanup(func() { runScope = old })
	runScope = func(_ context.Context, payload []byte) ([]byte, error) {
		var input struct {
			Patterns   []string `json:"patterns"`
			ModelsPath string   `json:"modelsPath"`
		}
		if err := json.Unmarshal(payload, &input); err != nil {
			t.Fatal(err)
		}
		if input.Patterns[0] != "amazon-bedrock/JP.*:high" || input.ModelsPath != "/test/models.json" {
			t.Fatalf("resolver input: %+v", input)
		}
		return []byte(`{"amazon-bedrock/JP.*:high":["amazon-bedrock\u0000jp.anthropic.x"],"missing":[]}`), nil
	}
	result, err := ResolveScope(context.Background(), []model.CatalogEntry{{Provider: "amazon-bedrock", ID: "jp.anthropic.x"}}, []string{"amazon-bedrock/JP.*:high", "missing"}, "/test/models.json")
	if err != nil {
		t.Fatal(err)
	}
	if !result.Selected["amazon-bedrock"+"\x00jp.anthropic.x"] || len(result.Matches["missing"]) != 0 {
		t.Fatalf("scope: %+v", result)
	}
}

func TestAbsentAndEmptyScopesIncludeAllModels(t *testing.T) {
	models := []model.CatalogEntry{{Provider: "amazon-bedrock", ID: "au.anthropic.x"}}
	all, err := ResolveScope(context.Background(), models, nil, "")
	if err != nil {
		t.Fatal(err)
	}
	empty, err := ResolveScope(context.Background(), models, []string{}, "")
	if err != nil {
		t.Fatal(err)
	}
	if len(all.Selected) != 1 || len(empty.Selected) != 1 {
		t.Fatalf("all=%v empty=%v", all, empty)
	}
}

func TestUnmatchedScopeFallsBackToAllModels(t *testing.T) {
	old := runScope
	t.Cleanup(func() { runScope = old })
	runScope = func(context.Context, []byte) ([]byte, error) {
		return []byte(`{"retired-*":[]}`), nil
	}
	models := []model.CatalogEntry{{Provider: "amazon-bedrock", ID: "jp.anthropic.x"}}
	result, err := ResolveScope(context.Background(), models, []string{"retired-*"}, "")
	if err != nil {
		t.Fatal(err)
	}
	if len(result.Selected) != 1 || len(result.Matches["retired-*"]) != 0 {
		t.Fatalf("Pi fallback lost or unmatched pattern hidden: %+v", result)
	}
}

func TestPiPackageDirSupportsInstalledLayouts(t *testing.T) {
	for _, layout := range []string{"npm", "managed launcher", "managed environment", "package override"} {
		t.Run(layout, func(t *testing.T) {
			root := t.TempDir()
			bin := filepath.Join(root, "agent", "bin", "pi")
			override, managed := "", ""
			var want string
			switch layout {
			case "npm":
				want = filepath.Join(root, "node_modules", "@earendil-works", "pi-coding-agent")
				bin = filepath.Join(want, "dist", "cli.js")
			case "managed launcher", "managed environment":
				install := filepath.Join(root, "agent", "install")
				if layout == "managed environment" {
					install = filepath.Join(root, "separate-install")
					managed = install
				}
				if err := os.MkdirAll(install, 0o700); err != nil {
					t.Fatal(err)
				}
				if err := os.WriteFile(filepath.Join(install, "current-version"), []byte("1.6.0\n"), 0o600); err != nil {
					t.Fatal(err)
				}
				want = filepath.Join(install, "releases", "1.6.0", "node_modules", "@earendil-works", "pi-coding-agent")
			case "package override":
				want = filepath.Join(root, "explicit-package")
				override = want
			}
			if err := os.MkdirAll(want, 0o700); err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(filepath.Join(want, "package.json"), []byte(`{"name":"@earendil-works/pi-coding-agent"}`), 0o600); err != nil {
				t.Fatal(err)
			}
			got, err := piPackageDir(bin, override, managed)
			if err != nil || got != want {
				t.Fatalf("package lookup: got %q, %v; want %q", got, err, want)
			}
		})
	}
}

func TestPiPackageDirRejectsInvalidExplicitOverride(t *testing.T) {
	if _, err := piPackageDir("/not-used/bin/pi", t.TempDir(), ""); err == nil || !strings.Contains(err.Error(), "PI_PACKAGE_DIR") {
		t.Fatalf("invalid explicit override ignored: %v", err)
	}
}

func TestPiPackageDirRejectsMissingAndInvalidManagedVersions(t *testing.T) {
	for _, version := range []string{"", ".", "..", "../elsewhere", "missing-release"} {
		t.Run(version, func(t *testing.T) {
			root := t.TempDir()
			if err := os.WriteFile(filepath.Join(root, "current-version"), []byte(version), 0o600); err != nil {
				t.Fatal(err)
			}
			if _, err := piPackageDir("/not-used/bin/pi", "", root); err == nil {
				t.Fatal("accepted an invalid or missing managed package")
			}
		})
	}
}

func TestPiScopeIntegration(t *testing.T) {
	if os.Getenv("ORCHARD_PI_INTEGRATION") != "1" {
		t.Skip("set ORCHARD_PI_INTEGRATION=1 to test the installed Pi resolver")
	}
	path := filepath.Join(t.TempDir(), "models.json")
	text := `{"providers":{"fixture-router":{"baseUrl":"https://test.invalid/v1","api":"openai-completions","apiKey":"local-test","models":[{"id":"same","name":"Fixture Friendly Model","contextWindow":1000,"maxTokens":100}]}}}`
	if err := os.WriteFile(path, []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
	models := []model.CatalogEntry{
		{Provider: "amazon-bedrock", ID: "jp.anthropic.x"},
		{Provider: "amazon-bedrock", ID: "same"},
		{Provider: "fixture-router", ID: "same"},
	}
	patterns := []string{"amazon-bedrock/JP.*:high", "fixture-router/same", "Friendly"}
	result, err := ResolveScope(context.Background(), models, patterns, path)
	if err != nil {
		t.Fatal(err)
	}
	if !result.Selected["amazon-bedrock"+"\x00jp.anthropic.x"] || !result.Selected["fixture-router\x00same"] || result.Selected["amazon-bedrock"+"\x00same"] {
		t.Fatalf("provider-qualified scope mismatch: %+v", result)
	}
	if len(result.Matches["Friendly"]) != 1 || result.Matches["Friendly"][0] != "fixture-router\x00same" {
		t.Fatalf("Pi model name matching lost: %+v", result.Matches)
	}
}

func TestScopeResolverFailureIsNotEmptyScope(t *testing.T) {
	old := runScope
	t.Cleanup(func() { runScope = old })
	runScope = func(context.Context, []byte) ([]byte, error) { return nil, errors.New("Pi unavailable") }
	if _, err := ResolveScope(context.Background(), nil, []string{"*"}, ""); err == nil {
		t.Fatal("scope failure ignored")
	}
}
