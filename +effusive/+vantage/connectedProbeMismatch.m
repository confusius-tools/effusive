function message = connectedProbeMismatch(probeName, expectedId, present, connectedId)
% Say why the connected probe is not the selected one, or nothing if it is.
%
% VSX checks the probe ID only when the connector reports one. The MiniProbe has
% no ID chip, so VSX runs any script on it, up to that script's voltage limit.
% A probe without an ID is therefore expected to report none, and a probe with
% one to report it.
%
% Parameters
% ----------
% probeName : char
%     Name of the selected probe, for the message.
% expectedId : double
%     `Trans.id` of the selected probe, or -1 for a probe without an ID chip.
% present : logical
%     Whether the connector senses a probe.
% connectedId : double
%     ID the connector reads, or -1 when it reads none.
%
% Returns
% -------
% char
%     Why the probe does not match, or empty when it does.

    arguments
        probeName (1, :) char
        expectedId (1, 1) double
        present (1, 1) logical
        connectedId (1, 1) double
    end

    message = '';
    if ~present
        message = sprintf('No probe is connected; the %s is selected.', probeName);
    elseif expectedId == -1 && connectedId ~= -1
        message = sprintf(['The connected probe reports ID %06X, but the %s has no ID: ' ...
            'select the connected probe.'], connectedId, probeName);
    elseif expectedId ~= -1 && connectedId == -1
        message = sprintf(['The connected probe has no ID, but the %s reports %06X: ' ...
            'it may be the MiniProbe. Select the connected probe, or add the %s to ' ...
            'system.probes_without_id_chip if it reports none.'], ...
            probeName, expectedId, probeName);
    elseif expectedId ~= connectedId
        message = sprintf(['The connected probe reports ID %06X, but the %s reports ' ...
            '%06X: select the connected probe.'], connectedId, probeName, expectedId);
    end
end
