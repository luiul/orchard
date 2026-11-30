package pipeline

import (
	"fmt"
	"sort"
	"strings"

	"github.com/luiul/orchard/internal/model"
	"github.com/luiul/orchard/internal/probe"
)

// SyncReady refuses to overwrite router definitions unless every deployed model
// passed its staged probe.
func (p *Pipeline) SyncReady() error {
	if p.Probes == nil || p.Probes.Tripped {
		return fmt.Errorf("probes did not complete")
	}
	if !p.Router.Reachable {
		return fmt.Errorf("one or more model sources did not respond")
	}
	if len(p.InvocableRouter()) == 0 {
		return fmt.Errorf("one provider has no verified models")
	}
	if len(p.RouterCandidates) != len(p.Router.Deployed) {
		return fmt.Errorf("router probe list does not cover deployment")
	}
	results := map[string]probe.Outcome{}
	for _, outcome := range p.Probes.Outcomes {
		if outcome.Status == probe.SKIP || outcome.Systemic {
			return fmt.Errorf("a probe was skipped or failed for a systemic reason")
		}
		key := outcome.Provider + "\x00" + outcome.ID
		if _, ok := results[key]; !ok || outcome.Status == probe.OK {
			results[key] = outcome
		}
	}
	var unprobed []string
	for _, id := range p.RouterCandidates {
		outcome, ok := results[model.Router+"\x00"+id]
		if !ok {
			unprobed = append(unprobed, id)
			continue
		}
		if outcome.Status != probe.OK {
			return fmt.Errorf("router model %s did not pass its staged Pi probe", id)
		}
	}
	if len(unprobed) != 0 {
		sort.Strings(unprobed)
		return fmt.Errorf("models not probed: %s", strings.Join(unprobed, ", "))
	}
	for _, row := range p.Rows() {
		if row.Candidate == model.Yes && row.Invocable == model.Unknown {
			return fmt.Errorf("probe outcome for %s is uncertain", row.ID)
		}
	}
	return nil
}
