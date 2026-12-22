from concurrent.futures import ThreadPoolExecutor


def take(site, workers=4):
    """Copy all tables while the shop is read-only. Returns the snapshot's name."""
    name = site.freeze()
    try:
        with ThreadPoolExecutor(workers) as pool:
            jobs = [pool.submit(site.copy, name, table) for table in site.tables()]
            for job in jobs:
                job.result()
    except Exception:
        site.abort(name)
        raise
    site.finish(name)
    return name
