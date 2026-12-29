// Package registry is storage-owned static data-module composition.
package registry

import (
	"github.com/XGroundControl/xgc-storage/engine"
	"github.com/XGroundControl/xgc-storage/modules/coredata"
)

// Compiled lists the data modules this binary can install and migrate. A
// manifest namespace uses one by naming its identifier.
func Compiled() []engine.Module {
	return []engine.Module{coredata.Module()}
}
