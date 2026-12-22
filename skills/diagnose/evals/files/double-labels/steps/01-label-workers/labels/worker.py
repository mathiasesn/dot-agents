class Worker:
    def __init__(self, queue, carrier):
        self.queue = queue
        self.carrier = carrier

    def step(self):
        """Handle one parcel. Returns False when there was nothing to do."""
        parcel = self.queue.claim()
        if parcel is None:
            return False
        try:
            tracking = self.carrier.book(parcel)
            self.queue.renew(parcel)
            page = self.carrier.label(tracking)
            self.queue.finish(parcel, tracking, page)
        except Exception:
            self.queue.release(parcel)
            raise
        return True
