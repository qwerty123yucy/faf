# Golden Lock Safety Intent

The recursive counter lock must preserve `(depth == 0) <-> (owner == 0)`, reject `UINT32_MAX` overflow without mutating state, and release ownership on final unlock.
