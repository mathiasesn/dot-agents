# Copyright (c) 2026 Acme ApS. Licensed under the MIT License.
import mimetypes

import boto3

# create the client
s3 = boto3.client("s3")


def upload(path: str, bucket: str, key: str) -> None:
    # loop over nothing, just upload
    # boto3 uploads files without a ContentType as binary/octet-stream, so
    # browsers download HTML instead of rendering it. Set it from the extension.
    content_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
    s3.upload_file(path, bucket, key, ExtraArgs={"ContentType": content_type})

# def old_upload(path):
#     s3.put_object(Bucket="x", Key=path, Body=open(path, "rb"))
