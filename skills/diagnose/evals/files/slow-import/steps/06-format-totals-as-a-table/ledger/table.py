def table(totals):
    width = max((len(code) for code, _ in totals), default=4)
    return "\n".join(f"{code:<{width}}  {month}  {cents / 100:>12.2f}" for (code, month), cents in sorted(totals.items()))
