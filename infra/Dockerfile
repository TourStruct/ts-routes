# The Lambda package for one region: routing engine, API code and that region's map data.
# "infra/staging.py" lays these files out in .build/image-<region>/ before the build.
# This image runs on AWS Lambda only. It is a packaging format, not a server.
FROM public.ecr.aws/lambda/python:3.13

COPY requirements.txt ${LAMBDA_TASK_ROOT}/
RUN pip install --no-cache-dir -r ${LAMBDA_TASK_ROOT}/requirements.txt

# Data first, code last: a code change then re-uploads only the small final layer.
COPY --chmod=0644 data/tiles.tar data/places.sqlite data/manifest.json data/region.json /opt/tsroutes/data/
# BuildKit applies --chmod to the folders COPY creates as well, which leaves them without the execute bit and the
# non-root Lambda user cannot open the data files. Make the folders readable and enterable.
RUN chmod 0755 /opt/tsroutes /opt/tsroutes/data
COPY tsroutes ${LAMBDA_TASK_ROOT}/tsroutes

ENV TSROUTES_DATA_DIR=/opt/tsroutes/data
CMD ["tsroutes.lambda_handler.handler"]
