function assertReceiveBufferFits(Resource)
% Fail early if one ensemble of RF does not fit in a receive buffer frame.
%
% Parameters
% ----------
% Resource : struct
%     VSX resources with `RcvBuffer(1)`.
%
% Raises
% ------
% effusive:receiveBufferTooLarge
%     If one frame, an RF super-frame, is larger than 2 GiB.
%
% Notes
% -----
% The Verasonics receive buffer cannot hold a super-frame above 2 GiB. The viewer
% blocks starting in that case (`effusive.budget`), and this is the same limit
% asserted where the sequence is built, in case the sequence is configured another
% way.

    arguments
        Resource (1, 1) struct
    end

    limitBytes = 2^31;
    frameBytes = double(Resource.RcvBuffer(1).rowsPerFrame) ...
        * double(Resource.RcvBuffer(1).colsPerFrame) * 2;  % int16.
    if frameBytes > limitBytes
        error('effusive:receiveBufferTooLarge', ...
            ['One ensemble of RF is %.2f GiB, above the 2 GiB receive buffer limit. ' ...
             'Reduce the ensemble size, the number of angles or the imaging depth.'], ...
            frameBytes / 2^30);
    end
end
