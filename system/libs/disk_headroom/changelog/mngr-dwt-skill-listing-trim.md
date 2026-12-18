The test that a path on another filesystem is not held to the quota is marked `@pytest.mark.flaky`, so CI retries it: it fails intermittently, depending on the sandbox it runs in (MIND-1061).
