// Why: values joined into page code keep <, > and line separators raw after JSON.stringify (CodeQL js/bad-code-sanitization).
export const jsLiteral = value => JSON.stringify(value).replace(/[<>\u2028\u2029]/g, character => "\\u" + character.charCodeAt(0).toString(16).padStart(4, "0"));
