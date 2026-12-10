## ADDED Requirements

### Requirement: Manage connections from a responsive server list

Connections SHALL show each server's identity, endpoint, authentication mode, account when known, connection state and active tool count. Administrators SHALL be able to reveal a registration form with a server-specific submit label. Members SHALL retain access to personal connection actions and GitHub Sync settings. Controls SHALL remain usable in English and Simplified Chinese at desktop and phone widths.

#### Scenario: Register a server from the list
- **WHEN** an administrator opens Connections and chooses Add server
- **THEN** a labeled registration form appears, supports the GitHub preset and closes upon successful registration
- **AND** a regular member sees personal connection controls without registration or discovery controls

#### Scenario: Refresh a catalog
- **WHEN** an administrator discovers tools for a server
- **THEN** the selected Discover tools button indicates activity with a spinning refresh icon, is disabled and exposes its busy state to assistive technology
- **AND** the result region stays empty during discovery and shows the total, added and removed counts after success, including zero changes
- **AND** on failure it displays a localized error and permits a retry

#### Scenario: Preserve an open registration during a redraw
- **WHEN** an administrator enters connection details and changes the interface language or refreshes another server on the same page
- **THEN** the registration form remains open with the entered values and the selected authentication fields available
- **AND** canceling, leaving Connections, or registering successfully clears the draft
