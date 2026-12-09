Takes the visitor to another page of this site once your answer shows, with the chat still open on this
conversation. Call it only when the visitor asks to go somewhere ("take me to the cases", "llévame al CV") or answers
yes to your offer to take them; never on your own initiative. `path` is a page of the site: a section's `url` from the
log or a tool, or one of its sections (`/es/cases/`, `/en/how-i-work/`, `/es/cv/`, `/en/blog/`, `/es/contact/`),
without a host. `language` is the language of your answer, and the path must be in it: `/es/...` for Spanish,
`/en/...` for English. A path that is not a page of the site in that language is refused, and nothing navigates.
