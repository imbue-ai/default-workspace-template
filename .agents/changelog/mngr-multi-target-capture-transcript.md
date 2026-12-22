update-self's test that an override with no upstream branch is kept as given is marked flaky: its local `git clone` can stall past the 10s test limit in CI.
