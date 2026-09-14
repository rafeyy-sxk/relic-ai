"""String helpers nobody wants to own."""


def word_lengths(text):
    out = []
    for word in text.split():
        out.append(len(word))
    return out


def total_characters(text):
    total = 0
    for word in text.split():
        total = total + len(word)
    return total


def longest_word(text):
    words = text.split()
    if not words:
        return ""
    longest = words[0]
    for w in words:
        if len(w) > len(longest):
            longest = w
    return longest


def initials(text):
    out = []
    for word in text.split():
        if word:
            out.append(word[0].upper())
    return out


def shout(text, excited):
    if excited:
        return text.upper() + "!"
    return text.upper()
