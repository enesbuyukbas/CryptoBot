# Build context: repository root. Only application source enters the image.
FROM mcr.microsoft.com/dotnet/sdk:10.0 AS build
WORKDIR /src
COPY backend-service/backend-service/backend-service.csproj backend-service/backend-service/packages.lock.json ./
RUN dotnet restore --locked-mode
COPY backend-service/backend-service/ ./
RUN dotnet publish -c Release --no-restore -o /out /p:UseAppHost=false

FROM mcr.microsoft.com/dotnet/aspnet:10.0 AS runtime
WORKDIR /app
COPY --from=build /out ./
COPY deployment/web/backend.production.json ./appsettings.Production.json
ENV ASPNETCORE_ENVIRONMENT=Production ASPNETCORE_HTTP_PORTS=8080 Hosting__HttpsRedirect=false
EXPOSE 8080
USER $APP_UID
ENTRYPOINT ["dotnet", "backend-service.dll"]
