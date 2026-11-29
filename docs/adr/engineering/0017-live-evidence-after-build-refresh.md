# Require a fresh session for a full-flow claim

A contributor can explicitly refresh the CLI in a kept live session from a working tree that includes uncommitted edits. Command evidence records the Git revision and the digest of the installed artifact so that two builds from the same revision remain distinguishable.

Publishing on build B from files prepared on build A demonstrates that B can publish A’s output. To establish that the full managed flow works on B, start a fresh session with that exact artifact and run fetch, prepare and publish there. Provisioning fresh services and storage rules out results inherited from the earlier run.
