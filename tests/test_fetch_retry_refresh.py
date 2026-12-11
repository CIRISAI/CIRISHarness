"""A Gradle retry asks the network again: --refresh-dependencies on attempts after the first."""
from ciris_harness import fetch_retry as fr


def test_gradle_retries_refresh_and_others_do_not():
    seen = []

    def runner(cmd, cwd, out):
        seen.append(list(cmd))
        return (1, "Could not resolve com.x:y:1") if len(seen) < 3 else (0, "")

    got = fr.run(["./gradlew", "assembleDebug"], runner=runner, sleep=lambda s: None)
    assert got.rc == 0
    assert seen[0] == ["./gradlew", "assembleDebug"]
    assert seen[1][-1] == "--refresh-dependencies" and seen[2][-1] == "--refresh-dependencies"

    seen.clear()
    fr.run(["make", "all"], runner=runner, sleep=lambda s: None)
    assert all("--refresh-dependencies" not in c for c in seen)
