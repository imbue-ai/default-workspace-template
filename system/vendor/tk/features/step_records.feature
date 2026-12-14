Feature: Step records (turn-bound progress markers)
  As an agent driving the chat progress view
  I want to create step records distinct from regular tickets
  So the per-agent progress timeline stays scoped to my own turn-bound work

  Background:
    Given a clean tickets directory

  Scenario: Create a step record stamps step: true
    When I run "ticket create 'Read the middleware' --step"
    Then the command should succeed
    And the created ticket should have field "step" with value "true"

  Scenario: Create a regular ticket leaves the step field absent
    When I run "ticket create 'Regular ticket'"
    Then the command should succeed
    And the created ticket should contain "id:"
    And the created ticket should not contain "step:"

  Scenario: A step record id carries a -step- segment
    # The segment lets a consumer (the chat progress view) tell a step from a
    # regular ticket by the id alone -- needed when the ticket file is gone and
    # the step: true frontmatter is unreadable.
    When I run "ticket create 'Progress marker' --step"
    Then the command should succeed
    And the output should match pattern "-step-"

  Scenario: A regular ticket id has no -step- segment
    When I run "ticket create 'Regular ticket'"
    Then the command should succeed
    And the output should not contain "-step-"

  Scenario: ticket ready hides step records by default
    When I run "ticket create 'Plain ticket'"
    Then the command should succeed
    When I run "ticket create 'Progress marker' --step"
    Then the command should succeed
    When I run "ticket ready"
    Then the command should succeed
    And the output should contain "Plain ticket"
    And the output should not contain "Progress marker"

  Scenario: ticket ready --only-steps lists only step records
    When I run "ticket create 'Plain ticket'"
    Then the command should succeed
    When I run "ticket create 'Progress marker' --step"
    Then the command should succeed
    When I run "ticket ready --only-steps"
    Then the command should succeed
    And the output should contain "Progress marker"
    And the output should not contain "Plain ticket"

  Scenario: ticket ready --include-steps lists both
    When I run "ticket create 'Plain ticket'"
    Then the command should succeed
    When I run "ticket create 'Progress marker' --step"
    Then the command should succeed
    When I run "ticket ready --include-steps"
    Then the command should succeed
    And the output should contain "Plain ticket"
    And the output should contain "Progress marker"

  Scenario: Creating a step prints a Created decoration line carrying the title
    # The chat progress view reads the title straight from tk's stdout (the
    # transcript), so create echoes "Created <id>: <title>" for steps.
    When I run "ticket create 'Look through recent changes' --step"
    Then the command should succeed
    And the output should contain "Created "
    And the output should contain ": Look through recent changes"

  Scenario: Creating a regular ticket prints only the bare id
    When I run "ticket create 'Regular ticket'"
    Then the command should succeed
    And the output should not contain "Created "

  Scenario: Starting a step echoes a tk-step title line
    Given a step record exists with ID "tt-step-strt" and title "Trace the toggle"
    When I run "ticket start tt-step-strt"
    Then the command should succeed
    And the output should contain "Updated tt-step-strt -> in_progress"
    And the output should contain "tk-step tt-step-strt title: Trace the toggle"

  Scenario: Closing a step echoes tk-step title and summary lines
    Given a step record exists with ID "tt-step-clz" and title "Register the theme"
    When I run "ticket close tt-step-clz 'Wired the new theme into the toggle.'"
    Then the command should succeed
    And the output should contain "Updated tt-step-clz -> closed"
    And the output should contain "tk-step tt-step-clz title: Register the theme"
    And the output should contain "tk-step tt-step-clz summary: Wired the new theme into the toggle."

  Scenario: Starting a regular ticket emits no tk-step line
    Given a ticket exists with ID "tt-plain-strt" and title "Plain work"
    When I run "ticket start tt-plain-strt"
    Then the command should succeed
    And the output should not contain "tk-step"

  Scenario: tk close <id> "summary" writes the summary into a Summary section
    Given a ticket exists with ID "tt-summable" and title "Summable"
    When I run "ticket close tt-summable 'Did the thing.'"
    Then the command should succeed
    And ticket "tt-summable" should have field "status" with value "closed"
    And ticket "tt-summable" should contain "## Summary"
    And ticket "tt-summable" should contain "Did the thing."

  Scenario: tk show renders separate Children and Steps sections
    Given a ticket exists with ID "tt-parent" and title "Parent ticket"
    When I run "ticket create 'Child ticket' --parent tt-parent"
    Then the command should succeed
    When I run "ticket create 'Step under parent' --parent tt-parent --step"
    Then the command should succeed
    When I run "ticket show tt-parent"
    Then the command should succeed
    And the output should contain "## Children"
    And the output should contain "Child ticket"
    And the output should contain "## Steps"
    And the output should contain "Step under parent"

  Scenario: tk create as a mngr agent stamps the agent and leaves assignee unset
    When I run "ticket create 'Filed ticket'" as agent "agent-A"
    Then the command should succeed
    And the created ticket should have field "agent" with value "agent-A"
    And the created ticket should not contain "assignee:"

  Scenario: tk start as a mngr agent auto-self-assigns
    Given a ticket exists with ID "tt-pickup" and title "Pickup target"
    When I run "ticket start tt-pickup" as agent "agent-B"
    Then the command should succeed
    And ticket "tt-pickup" should have field "assignee" with value "agent-B"

  Scenario: tk start warns when reassigning across agents
    Given a ticket exists with ID "tt-conflict" and title "Already assigned"
    When I run "ticket assign tt-conflict old-agent"
    Then the command should succeed
    When I run "ticket start tt-conflict" as agent "new-agent"
    Then the command should succeed
    And the output should contain "reassigning"
    And ticket "tt-conflict" should have field "assignee" with value "new-agent"

  Scenario: tk assign sets the assignee field
    Given a ticket exists with ID "tt-assignable" and title "Assignable"
    When I run "ticket assign tt-assignable some-agent"
    Then the command should succeed
    And ticket "tt-assignable" should have field "assignee" with value "some-agent"

  Scenario: tk unassign clears the assignee value
    Given a ticket exists with ID "tt-unassignable" and title "Unassignable"
    When I run "ticket assign tt-unassignable temp-agent"
    Then the command should succeed
    When I run "ticket unassign tt-unassignable"
    Then the command should succeed
    And ticket "tt-unassignable" should not contain "temp-agent"

  Scenario: A step made in a recurrence is scoped to the recurrence, and a regular ticket to the chat
    When I run "ticket create 'Gather the news' --step" as agent "digest" of chat "agent-c" in recurrence "recurrence-agent-r2"
    Then the command should succeed
    And the created ticket should have field "agent" with value "recurrence-agent-r2"
    When I run "ticket create 'Follow up on the outage'" as agent "digest" of chat "agent-c" in recurrence "recurrence-agent-r2"
    Then the command should succeed
    And the created ticket should have field "agent" with value "agent-c"

  Scenario: tk steps in a recurrence lists that recurrence's steps only
    When I run "ticket create 'Step of the last run' --step" as agent "digest" of chat "agent-c" in recurrence "recurrence-agent-r1"
    Then the command should succeed
    When I run "ticket create 'Step of this run' --step" as agent "digest" of chat "agent-c" in recurrence "recurrence-agent-r2"
    Then the command should succeed
    When I run "ticket create 'Step of the chat' --step" as agent "digest" of chat "agent-c"
    Then the command should succeed
    When I run "ticket steps" as agent "digest" of chat "agent-c" in recurrence "recurrence-agent-r2"
    Then the command should succeed
    And the output should contain "Step of this run"
    And the output should not contain "Step of the last run"
    And the output should not contain "Step of the chat"

  Scenario: Another agent of the same recurrence lists the recurrence's steps
    # As after a switch inside the recurrence, which gives the chat a new agent
    # carrying the same recurrence id.
    When I run "ticket create 'Step before the switch' --step" as agent "digest" of chat "agent-c" in recurrence "recurrence-agent-r2"
    Then the command should succeed
    When I run "ticket steps" as agent "digest-switched" of chat "agent-c" in recurrence "recurrence-agent-r2"
    Then the command should succeed
    And the output should contain "Step before the switch"

  Scenario: A step made outside a recurrence, or in an empty one, is scoped to the chat
    When I run "ticket create 'Step with no recurrence' --step" as agent "digest" of chat "agent-c"
    Then the command should succeed
    And the created ticket should have field "agent" with value "agent-c"
    When I run "ticket create 'Step with an empty recurrence' --step" as agent "digest" of chat "agent-c" in recurrence ""
    Then the command should succeed
    And the created ticket should have field "agent" with value "agent-c"
    When I run "ticket steps" as agent "digest" of chat "agent-c"
    Then the command should succeed
    And the output should contain "Step with no recurrence"
    And the output should contain "Step with an empty recurrence"
    When I run "ticket steps" as agent "digest" of chat "agent-c" in recurrence ""
    Then the command should succeed
    And the output should contain "Step with no recurrence"
    And the output should contain "Step with an empty recurrence"

  Scenario: Another chat's step cannot be started
    # Steps are private to the chat that created them: a chat's progress view
    # draws every step its agent's output names, so starting another chat's step
    # shows it in the wrong chat and changes the other chat's record.
    Given a step record exists with ID "tt-step-theirs" and title "Their step" created by "chat-other"
    And ticket "tt-step-theirs" has status "closed"
    When I run "ticket start tt-step-theirs" as chat "chat-mine" on agent "agent-mine"
    Then the command should fail
    And the output should contain "belongs to 'chat-other'"
    And ticket "tt-step-theirs" should have field "status" with value "closed"
    And ticket "tt-step-theirs" should not contain "started:"

  Scenario: Another chat's step cannot be closed
    Given a step record exists with ID "tt-step-theirs" and title "Their step" created by "chat-other"
    When I run "ticket close tt-step-theirs 'Finished it.'" as chat "chat-mine" on agent "agent-mine"
    Then the command should fail
    And the output should contain "belongs to 'chat-other'"
    And ticket "tt-step-theirs" should have field "status" with value "open"
    And ticket "tt-step-theirs" should not contain "## Summary"
    And ticket "tt-step-theirs" should not contain "closed:"

  Scenario: Another agent's step cannot be reopened
    Given a step record exists with ID "tt-step-theirs" and title "Their step" created by "agent-other"
    And ticket "tt-step-theirs" has status "closed"
    When I run "ticket reopen tt-step-theirs" as agent "agent-mine"
    Then the command should fail
    And the output should contain "belongs to 'agent-other'"
    And ticket "tt-step-theirs" should have field "status" with value "closed"

  Scenario: Another chat's step cannot have its status set
    Given a step record exists with ID "tt-step-theirs" and title "Their step" created by "chat-other"
    When I run "ticket status tt-step-theirs in_progress" as chat "chat-mine" on agent "agent-mine"
    Then the command should fail
    And the output should contain "belongs to 'chat-other'"
    And ticket "tt-step-theirs" should have field "status" with value "open"

  Scenario: A chat starts its own step
    Given a step record exists with ID "tt-step-mine" and title "My step" created by "chat-mine"
    When I run "ticket start tt-step-mine" as chat "chat-mine" on agent "agent-mine"
    Then the command should succeed
    And ticket "tt-step-mine" should have field "status" with value "in_progress"

  Scenario: A chat restarts its own closed step
    Given a step record exists with ID "tt-step-mine" and title "My step" created by "chat-mine"
    And ticket "tt-step-mine" has status "closed"
    When I run "ticket start tt-step-mine" as chat "chat-mine" on agent "agent-mine"
    Then the command should succeed
    And ticket "tt-step-mine" should have field "status" with value "in_progress"

  Scenario: A step stamped with the agent's name still belongs to that agent's chat
    # Steps created before steps were scoped by chat id carry the agent's name.
    Given a step record exists with ID "tt-step-mine" and title "My step" created by "agent-mine"
    When I run "ticket close tt-step-mine 'Did it.'" as chat "chat-mine" on agent "agent-mine"
    Then the command should succeed
    And ticket "tt-step-mine" should have field "status" with value "closed"

  Scenario: An agent of a recurrence starts and closes a step it made
    When I run "ticket create 'Gather the news' --step" as agent "digest" of chat "agent-c" in recurrence "recurrence-agent-r2"
    Then the command should succeed
    When I run "ticket start" on the created ticket as agent "digest" of chat "agent-c" in recurrence "recurrence-agent-r2"
    Then the command should succeed
    When I run "ticket close 'Gathered it.'" on the created ticket as agent "digest" of chat "agent-c" in recurrence "recurrence-agent-r2"
    Then the command should succeed
    And the created ticket should have field "status" with value "closed"

  Scenario: An agent of another recurrence of the chat cannot change the recurrence's step
    When I run "ticket create 'Gather the news' --step" as agent "digest" of chat "agent-c" in recurrence "recurrence-agent-r1"
    Then the command should succeed
    When I run "ticket start" on the created ticket as agent "digest" of chat "agent-c" in recurrence "recurrence-agent-r2"
    Then the command should fail
    And the output should contain "belongs to 'recurrence-agent-r1'"
    And the created ticket should have field "status" with value "open"

  Scenario: A step with no recorded creator can be started by any agent
    Given a step record exists with ID "tt-step-anon" and title "Unstamped step"
    When I run "ticket start tt-step-anon" as agent "agent-mine"
    Then the command should succeed
    And ticket "tt-step-anon" should have field "status" with value "in_progress"

  Scenario: Someone outside an agent can change any step
    Given a step record exists with ID "tt-step-theirs" and title "Their step" created by "chat-other"
    When I run "ticket close tt-step-theirs 'Closed by hand.'" outside an agent
    Then the command should succeed
    And ticket "tt-step-theirs" should have field "status" with value "closed"

  Scenario: Another agent's regular ticket can still be picked up
    Given a ticket exists with ID "tt-shared" and title "Shared work" created by "agent-other"
    When I run "ticket start tt-shared" as agent "agent-mine"
    Then the command should succeed
    And ticket "tt-shared" should have field "status" with value "in_progress"

  Scenario: Starting the first step of a mistyped listing leaves another chat's step alone
    # Neither `--status open` nor `--format id` is a `tk ls` argument; a listing
    # that skipped them would hand `start` every chat's steps to pick from.
    Given a step record exists with ID "chtdc-step-7s70" and title "Get the plan approved" created by "chat-other"
    And ticket "chtdc-step-7s70" has status "closed"
    And a step record exists with ID "wor-step-n5i0" and title "Find the projects" created by "chat-mine"
    When I run the shell command "ticket start $(ticket ls --only-steps --status open --format id)" as chat "chat-mine" on agent "agent-mine"
    Then the command should fail
    And the output should contain "unknown argument '--status'"
    And ticket "chtdc-step-7s70" should have field "status" with value "closed"
    And ticket "chtdc-step-7s70" should not contain "started:"
    And ticket "wor-step-n5i0" should have field "status" with value "open"
