# interface-localization Specification

## Purpose

Users of English and Simplified Chinese can sign in, configure Agents and continue tasks. The account saves their language preference so that switching languages or returning later lets them work with the original content in a familiar interface.

## Requirements

### Requirement: English default and account language preference

The interface MUST offer English and Simplified Chinese, and show English on the first visit when no preference exists. Both the sign-in page and the signed-in user menu provide a language selector.

#### Scenario: Select Chinese on the sign-in page on the first visit

- **WHEN** a user with no saved preference first opens the sign-in page in a browser configured for Chinese, explicitly selects Simplified Chinese and signs in
- **THEN** the sign-in page initially uses English and switches to Chinese immediately after the user selects it. Signing in saves that choice to the account.

#### Scenario: Restore an account preference in another browser

- **WHEN** the account has a saved Simplified Chinese preference and the user signs in from a new browser
- **THEN** the sign-in page initially appears in English. After sign-in, the interface automatically uses the Simplified Chinese preference saved on the account.

### Requirement: Switch the interface language in place

Switching languages MUST update platform text on the sign-in, Agent configuration, Router, task and thread views, including statuses, loading states, empty states and errors. Agent names, instructions, messages, tool data and drafts retain their original text.

#### Scenario: Switch back to English while editing a draft in a thread

- **WHEN** the user creates a GitHub assistant in the Chinese interface, opens its thread, enters a draft and selects English from the user menu
- **THEN** labels and statuses switch to English immediately. The current page, thread, draft, user-entered names and message history are preserved. The next sign-in uses English.

#### Scenario: Loading and error feedback

- **WHEN** the user waits for a task or encounters a request error in either supported language
- **THEN** the platform displays loading states and error messages in that language. External material and tool return values retain their original text.

#### Scenario: Switch languages while an error is visible

- **WHEN** the page shows a system error and the user switches the interface language in place
- **THEN** the same visible error immediately appears in the newly selected language without the user having to trigger it again.

#### Scenario: Historical errors can still be translated after a retry

- **WHEN** a run fails and the user retries in the original thread and switches languages
- **THEN** the historical error uses the current interface language while the new run is queued, while it executes and after it completes. User messages and successful replies retain their original text.
