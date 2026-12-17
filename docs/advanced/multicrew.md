# Multicrew

Multicrew lets you fly with up to three active AI characters. Start with one main assistant and one specialist. **Assign each event to at most one character** unless you want several crew members to comment every time it happens.

## Choose your main character

With Multicrew enabled, use **Add to Crew** in the **Standby Roster** to bring a character aboard. Give each character a distinct name and voice so you can tell them apart.

The star in **Active Crew** marks your **primary character**. This is your main assistant and the default speaker when a reply has no named speaker. Hover over another active portrait and select the star to make that character primary. To move your current primary to **Standby**, choose a new primary first.

## Keep character prompts short

The AI receives all active character prompts together. Keep each as short as possible. One sentence describing the character’s job and speaking style is usually enough. For example:

- **Ada (primary):** “You’re the ship’s computer. Give calm, concise answers with a dry sense of humour.”
- **Pip (navigator):** “You’re an enthusiastic navigator. Point out unusual discoveries in a few words.”

## Divide up reactions

Use **Reactions** to decide who speaks when an event happens. If everyone has **React** enabled for docking, the whole crew will be prompted to respond every time you dock. Choosing a primary character doesn’t prevent this.

Here’s how you could split the duties between Ada and Pip:

| Event | Ada | Pip |
| --- | --- | --- |
| Docked | React | No react (known) |
| Entered a new system (FSDJump) | No react (known) | React |

**No react (known)** keeps the event in the conversation context without prompting that character to speak. Use it for everyone if you want the crew to know what happened but stay quiet.

### Check for overlaps

1. Open **Reactions → Multicrew preview**. Look for events with a count greater than one.
2. Select the count and leave only the crew member you want to hear from selected.
3. Click outside the dropdown to save, or press **Escape** to cancel.

Check the preview again whenever you add a character, especially if you copied an existing one. See [Event reactions](../25_reactions.md) for more about the individual settings.
