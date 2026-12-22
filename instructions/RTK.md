# RTK - Rust Token Killer

**Usage**: Token-optimized CLI proxy (60-90% savings on dev operations)

## Meta Commands (always use rtk directly)

```bash
rtk gain              # Show token savings analytics
rtk gain --history    # Show command usage history with savings
rtk discover          # Analyze Claude Code history for missed opportunities
rtk proxy <cmd>       # Execute raw command without filtering (for debugging)
```

## Hook-Based Usage

All other commands are automatically rewritten by the Claude Code hook.
Example: `git status` → `rtk git status` (0 tokens overhead)

When exact output matters (`--help`, `--porcelain`, `ps`), run `rtk proxy <cmd>`. The rewritten output can be compacted or truncated. Do the same for `find` with compound expressions (`-not`, `-exec`), which `rtk find` rejects.
