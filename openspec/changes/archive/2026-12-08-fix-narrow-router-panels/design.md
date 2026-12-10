# Design

## Context

Router and child threads already use the same native disclosure controls. The narrow-screen styles use the members section, which is specific to child threads, to identify where to show the panels. Router renders the controls but hides their parent container.

## Decisions

- Use the same narrow-screen panel layout above the conversation in Router and in child threads. Reuse the existing controls and each view's initial state so the narrow layout does not duplicate controls or state.
- Keep the panel area's maximum height and scrolling behavior so the chat and its composer remain accessible.
- In Chrome, verify the state using visible headings, task filters, task cards and conversation links. Test 390px for the phone layout and 850px for the boundary of the narrow-screen styles.
