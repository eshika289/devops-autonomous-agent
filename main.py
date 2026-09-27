import boto3

def get_objects(s3_bucket_name, prefix=""):
    """
    Get a list of objects in an S3 bucket with a specific prefix.

    :param s3_bucket_name: Name of the S3 bucket
    :param prefix: Prefix to filter objects
    :return: List of object keys
    """
    s3_client = boto3.client('s3')
    paginator = s3_client.get_paginator('list_objects_v2')
    page_iterator = paginator.paginate(Bucket=s3_bucket_name, Prefix=prefix)

    object_keys = []
    for page in page_iterator:
        if 'Contents' in page:
            for obj in page['Contents']:
                object_keys.append(obj['Key'])

    return object_keys


s3_bucket_name = ''  
objects = get_objects(s3_bucket_name, prefix)
print(f"Objects in bucket '{s3_bucket_name}' with prefix '{prefix}':")
for obj_key in objects:
    print(obj_key)