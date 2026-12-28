# Can provisioning exceed quota?

Java 17–21 · [Decision logic](CloudQuota.java) · [Executable checks](Demo.java)

Eight workers request two vCPUs each. The quota is eight. A reservation is keyed by VM identity.

From this directory run `sh run.sh` with JDK 17 or 21. The program checks **Different VMs** and **Same VM** and prints both traces. A failed invariant exits with a nonzero status.

This standalone port isolates the core decision using in-memory state. The original interface and storage remain in the parent project. The [Spring Boot lab](https://wbdevkz.github.io/java-backend-lab/#CloudQuota) presents the same cases. Synthetic examples developed with Codex.
