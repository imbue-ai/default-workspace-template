Feature: Ticket Status Management
  As a user
  I want to change ticket statuses
  So that I can track progress on tasks

  Background:
    Given a clean tickets directory
    And a ticket exists with ID "test-0001" and title "Test ticket"

  Scenario: Set status to in_progress
    When I run "ticket status test-0001 in_progress"
    Then the command should succeed
    And the output should be "Updated test-0001 -> in_progress"
    And ticket "test-0001" should have field "status" with value "in_progress"

  Scenario: Set status to closed
    When I run "ticket status test-0001 closed"
    Then the command should succeed
    And the output should be "Updated test-0001 -> closed"
    And ticket "test-0001" should have field "status" with value "closed"

  Scenario: Set status to open
    Given ticket "test-0001" has status "closed"
    When I run "ticket status test-0001 open"
    Then the command should succeed
    And the output should be "Updated test-0001 -> open"
    And ticket "test-0001" should have field "status" with value "open"

  Scenario: Start command sets status to in_progress
    When I run "ticket start test-0001"
    Then the command should succeed
    And the output should be "Updated test-0001 -> in_progress"
    And ticket "test-0001" should have field "status" with value "in_progress"

  Scenario: Close command sets status to closed
    When I run "ticket close test-0001"
    Then the command should succeed
    And the output should be "Updated test-0001 -> closed"
    And ticket "test-0001" should have field "status" with value "closed"

  Scenario: Start command stamps a started timestamp
    When I run "ticket start test-0001"
    Then the command should succeed
    And ticket "test-0001" should have a valid "started" timestamp

  Scenario: Close command stamps a closed timestamp
    When I run "ticket close test-0001"
    Then the command should succeed
    And ticket "test-0001" should have a valid "closed" timestamp

  Scenario: Reopen command sets status to open
    Given ticket "test-0001" has status "closed"
    When I run "ticket reopen test-0001"
    Then the command should succeed
    And the output should be "Updated test-0001 -> open"
    And ticket "test-0001" should have field "status" with value "open"

  Scenario: Invalid status value
    When I run "ticket status test-0001 invalid"
    Then the command should fail
    And the output should contain "Error: invalid status 'invalid'"
    And the output should contain "open in_progress closed"

  Scenario: Status of non-existent ticket
    When I run "ticket status nonexistent open"
    Then the command should fail
    And the output should contain "Error: ticket 'nonexistent' not found"

  Scenario: Status command with partial ID
    When I run "ticket status 0001 in_progress"
    Then the command should succeed
    And ticket "test-0001" should have field "status" with value "in_progress"

  Scenario: Start takes one ticket id
    Given a ticket exists with ID "test-0002" and title "Second ticket"
    When I run "ticket start test-0001 test-0002"
    Then the command should fail
    And the output should contain "takes one ticket id"
    And ticket "test-0001" should have field "status" with value "open"
    And ticket "test-0002" should have field "status" with value "open"

  Scenario: Reopen takes one ticket id
    Given a ticket exists with ID "test-0002" and title "Second ticket"
    And ticket "test-0001" has status "closed"
    And ticket "test-0002" has status "closed"
    When I run "ticket reopen test-0001 test-0002"
    Then the command should fail
    And the output should contain "takes one ticket id"
    And ticket "test-0001" should have field "status" with value "closed"
    And ticket "test-0002" should have field "status" with value "closed"

  Scenario: Status takes one ticket id and one status
    When I run "ticket status test-0001 in_progress closed"
    Then the command should fail
    And the output should contain "takes one ticket id and one status"
    And ticket "test-0001" should have field "status" with value "open"
