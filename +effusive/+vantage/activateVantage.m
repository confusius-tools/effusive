function activateVantage(vantagePath)
% Activate a Vantage project folder.
%
% Parameters
% ----------
% vantagePath : str
%     Path to a Vantage project folder.
arguments
    vantagePath {mustBeFolder}
end

    currentDirectory = pwd;
    restoreDirectory = onCleanup(@() cd(currentDirectory));

    cd(vantagePath);
    activate(showEula=false);
end
