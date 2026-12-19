function checkConnectedProbe(probeName, Trans, Resource)
% Refuse to start when the connected probe is not the selected one.
%
% See `effusive.vantage.connectedProbeMismatch` for why VSX's own check is not
% enough.
%
% Parameters
% ----------
% probeName : char
%     Name of the selected probe.
% Trans : struct
%     Transducer structure of the selected probe; `Trans.id` is -1 for a probe
%     without an ID chip.
% Resource : struct
%     VSX resources; `Resource.Parameters.Connector(1)` is the connector checked,
%     the first when unset.
%
% Raises
% ------
% effusive:vantage:wrongProbe
%     If no probe is connected, or it is not the selected one.

    connector = 1;
    if isfield(Resource.Parameters, 'Connector') && ~isempty(Resource.Parameters.Connector)
        connector = Resource.Parameters.Connector(1);
    end
    [presence, ~, id] = getConnectorInfo();
    % Presence is -1 on a connector that cannot sense a probe.
    message = effusive.vantage.connectedProbeMismatch( ...
        probeName, Trans.id, presence(connector) ~= 0, id(connector));
    if ~isempty(message)
        error('effusive:vantage:wrongProbe', '%s', message);
    end
end
