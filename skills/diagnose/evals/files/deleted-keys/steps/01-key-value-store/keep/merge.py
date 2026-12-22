def newest(sources):
    """Combine {key: [seq, value]} maps, keeping the record with the highest sequence number."""
    merged = {}
    for source in sources:
        for key, record in source.items():
            if key not in merged or record[0] > merged[key][0]:
                merged[key] = record
    return merged


def live(records):
    return {key: record for key, record in records.items() if record[1] is not None}


def pick(sizes, fan_in):
    """Choose `fan_in` neighbouring tables to merge: the run with the fewest records. Returns its start."""
    if len(sizes) <= fan_in:
        return None
    return min(range(len(sizes) - fan_in + 1), key=lambda i: sum(sizes[i : i + fan_in]))
