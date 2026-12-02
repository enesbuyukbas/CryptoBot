# Python 3.11 Lambda remains supported; pin the tested base image.
FROM public.ecr.aws/lambda/python:3.11@sha256:8261b569908b68a09ff4b72a8c3dd35f6a3469338dd7f2896ce0add8d70d8ba7 AS build

# Preserve the versioned numerical engine. Build tools stay out of the runtime.
RUN yum install -y gcc gcc-c++ make wget tar gzip && \
    wget -q https://sourceforge.net/projects/ta-lib/files/ta-lib/0.4.0/ta-lib-0.4.0-src.tar.gz && \
    tar -xzf ta-lib-0.4.0-src.tar.gz && \
    cd ta-lib && ./configure --prefix=/opt/ta-lib && make && make install
ENV TA_INCLUDE_PATH=/opt/ta-lib/include
ENV TA_LIBRARY_PATH=/opt/ta-lib/lib
ENV LD_LIBRARY_PATH=/opt/ta-lib/lib:${LD_LIBRARY_PATH}
COPY requirements.txt requirements.lock.txt requirements-build.txt ./
RUN pip install --no-cache-dir -c requirements.lock.txt numpy -r requirements-build.txt && \
    pip wheel --no-cache-dir --no-build-isolation -r requirements.lock.txt -r requirements-build.txt -w /wheels

FROM public.ecr.aws/lambda/python:3.11@sha256:8261b569908b68a09ff4b72a8c3dd35f6a3469338dd7f2896ce0add8d70d8ba7
COPY --from=build /opt/ta-lib/lib /opt/ta-lib/lib
ENV LD_LIBRARY_PATH=/opt/ta-lib/lib:${LD_LIBRARY_PATH}
COPY requirements.txt requirements.lock.txt requirements-build.txt ./
RUN --mount=type=bind,from=build,source=/wheels,target=/wheels \
    pip install --no-cache-dir --no-index --find-links=/wheels -r requirements.lock.txt -r requirements-build.txt && pip check
# Only application modules: never include local environments, tests or secrets.
COPY *.py ${LAMBDA_TASK_ROOT}/
CMD ["main.handler"]
