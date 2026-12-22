# relay

Workers on several hosts take jobs from a shared state directory (an NFS mount).
A worker holds a lease on a job while it runs. If the worker dies, another one takes
the job once the lease has run out. A failed job is retried after a growing delay.

All hosts run in Europe/Copenhagen. Run the tests with `python3 -m unittest discover`.
