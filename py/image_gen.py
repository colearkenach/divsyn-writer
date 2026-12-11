"""Pictures are made by the local writer only: the hosted page has no image_gen."""


class ImageError(Exception):
    pass


class ImageJobs:
    def __init__(self, app):
        raise ImageError("pictures are made in the local writer")
